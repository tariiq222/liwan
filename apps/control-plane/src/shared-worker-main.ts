import { realpathSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
import { dispatchRestorePublication } from './shared/restore-publication.js'
import type { Pool } from 'pg'
import { getConfig, requireInvoiceCutoff } from './config.js'
import { createPool, requireServingDatabase } from './db.js'
import { claimServiceNonce, startServiceNoncePruning } from './service-nonces.js'
import { createOdooAdapter, reconcileOdooOnboardings } from './shared/odoo-adapter.js'
import { sharedOnboardingEnabled } from './shared/onboarding.js'
import { createCommercialScheduler } from './commercial/scheduler.js'
import { paymentAdapterFromEnv } from './commercial/payment-adapter.js'
import { mailAdapterFromEnv, SCHEDULED_MAIL_SEND_TIMEOUT_MS } from './commercial/mail-adapter.js'
import { createAdminPasswordRunner } from './shared/admin-password-runner.js'
import { loadSharedRuntimeConfig } from './shared/runtime-config.js'
import { startInternalEffectServer } from './shared/internal-effect-server.js'
import { runSharedWorker } from './shared/job-runner.js'
import { createMaintenanceRunner, type MaintenanceStep } from './shared/job-loop.js'
import { processJobRecoveries, retireCleanedRoutes } from './shared/job-recovery.js'
import { processFoundingRetryRequests } from './billing-source/founding-retry.js'
import { processFoundingClosures } from './billing-source/founding-closure.js'
import { processJobAbandonments } from './shared/job-abandon.js'
import { onShutdownSignal } from './shutdown.js'
import { createDeletionEffects } from './shared/tenant-deletion-effects-runner.js'
import { createTenantStorageRunner } from './shared/tenant-storage-runner.js'
import { runTenantStorageLoop } from './shared/tenant-storage.js'
import { logText } from './log-text.js'
import { startWorkerHeartbeat, recordAvailability, type AvailabilityComponent } from './service-health.js'
import { telegramSenderFromEnv } from './commercial/telegram-adapter.js'
import { createReleaseAdmission } from './shared/release-admission.js'
import { createBillingSourceRunner } from './billing-source/runner.js'
import { raiseDemoAlert } from './demo/alerts.js'
import { createDemoCrmReadiness } from './demo/crm-readiness.js'
import { createCrmClient } from './demo/crm-client.js'
import { createLeadDelivery } from './demo/lead-delivery.js'
import { createDemoEngine } from './demo/scheduler.js'

export async function runSharedWorkerMain(): Promise<void> {
  const admission = createReleaseAdmission(process.env)
  if (!admission.check()) return
  const config = getConfig()
  if (config.billingSource?.key) requireInvoiceCutoff(config.billingSource)
  if (!await sharedOnboardingEnabled(config)) throw Error('shared_adapter_unavailable')
  if (!admission.check()) return
  const pool = createPool(config.databaseUrl, { max: 8 })
  const controller = new AbortController()
  const signal = controller.signal
  const stopping = AbortSignal.any([signal, admission.signal])
  // A normal shutdown retains its cancellation behavior. A release stop after revoking the permit drains admitted work.
  onShutdownSignal(() => { if (admission.check()) controller.abort() })
  admission.watch(stopping)
  let scheduler: ReturnType<typeof createCommercialScheduler> | undefined
  let billingSource: ReturnType<typeof createBillingSourceRunner> | undefined
  let storageLoop: Promise<void> | undefined
  let stopPruning: (() => void) | undefined
  try {
    await admission.dispatch(() => requireServingDatabase(pool))
    if (!admission.check() || signal.aborted) return
    const demoCrm = config.demo ? createCrmClient({ url: config.demo.crmUrl }) : undefined
    const demoReadiness = createDemoCrmReadiness({ pool, crm: demoCrm, settings: config.demo })
    await demoReadiness.clear()
    const startedAt = new Date()
    // The worker's own beat runs on a timer, not in the job loop: a long backup or restore holds the loop, not the timer.
    const heartbeatQuery = (text: string, values: unknown[]) => admission.dispatch(() => pool.query(text, values))
      ?? Promise.reject(new Error('shared_worker_release_fenced'))
    startWorkerHeartbeat({ query: heartbeatQuery as Pool['query'] }, { startedAt, signal: stopping })
    const adapter = createOdooAdapter(pool, config, signal)
    let paymentAdapter: ReturnType<typeof paymentAdapterFromEnv> | undefined
    let mailAdapter: ReturnType<typeof mailAdapterFromEnv> | undefined
    let telegramSender: ReturnType<typeof telegramSenderFromEnv> | undefined
    const adapterReports: Promise<void>[] = []
    const reportAdapter = (component: AvailabilityComponent, error?: unknown) => {
      const report = admission.dispatch(() => recordAvailability(pool, component, { startedAt, error }))
      if (report) adapterReports.push(report)
    }
    try { paymentAdapter = paymentAdapterFromEnv(process.env); reportAdapter('payment_adapter') }
    catch (error) { console.error('commercial payment adapter unavailable: %s', logText(error)); reportAdapter('payment_adapter', error) }
    try { mailAdapter = mailAdapterFromEnv(process.env, SCHEDULED_MAIL_SEND_TIMEOUT_MS); reportAdapter('mail_adapter') }
    catch (error) { console.error('commercial mail adapter unavailable: %s', logText(error)); reportAdapter('mail_adapter', error) }
    // No channel configured is a choice, not a failure: nothing is reported for it.
    try { telegramSender = telegramSenderFromEnv(process.env); if (telegramSender) reportAdapter('alert_channel') }
    catch (error) { console.error('telegram alert channel unavailable: %s', logText(error)); reportAdapter('alert_channel', error) }
    await Promise.all(adapterReports)
    const isStopping = () => stopping.aborted || !admission.check()
    if (isStopping()) return
    const effect = config.internalEffect
    // The password effect runs here because only the worker may reach Docker; control-api calls it over authenticated HTTPS.
    try {
      if (effect?.host && effect.port && effect.tls) {
        const runner = createAdminPasswordRunner(pool, config)
        startInternalEffectServer({ host: effect.host, port: effect.port, tls: effect.tls }, {
          key: effect.key, admission, inFlight: new Set<string>(),
          run: (input, requestSignal) => runner(input, AbortSignal.any([requestSignal, signal])),
          claimNonce: (issuer, nonce, timestamp) => claimServiceNonce(pool, { issuer, nonce, timestamp }),
        }, stopping)
        stopPruning = startServiceNoncePruning(pool, admission.dispatch)
        stopping.addEventListener('abort', stopPruning, { once: true })
      }
    } catch { console.error('internal_effect_unavailable', 'start_failed') }
    const commercial = scheduler = createCommercialScheduler({
      pool, config, env: process.env, paymentAdapter, mailAdapter, telegramSender: telegramSender ?? undefined,
      subscriptionRunner: adapter.subscriptionRunner, usageRunner: adapter.observeUsage, tenantStatusRunner: adapter.setTenantStatus,
      tenantDeletionEffects: createDeletionEffects(config, loadSharedRuntimeConfig(config.sharedRuntimeConfigPath!), signal),
      signal, admission,
    })
    const log = (message: string, error?: unknown) => console.error('%s %s', logText(message), logText(error instanceof Error ? error.stack ?? error.message : error, 2000))
    // Per-tenant object storage (bucket, key, fs.storage): off unless the operator turns it on, and only for SaaS tenants.
    const storageRunner = config.tenantStorageEnabled ? createTenantStorageRunner(pool, config) : undefined
    // The Liwan instance as a billing source: off unless the operator sets its mapping (and, for this process, its key).
    billingSource = config.billingSource ? createBillingSourceRunner({ pool, config, signal, admission, log }) : undefined
    const billingSourceRunner = billingSource
    // The disposable demos, in shared mode also when switched off: a demo already running is still ended and dropped.
    const demo = createDemoEngine({
      pool, config, runtime: loadSharedRuntimeConfig(config.sharedRuntimeConfigPath!), settings: config.demo, signal: stopping, log,
      leadDelivery: config.demo ? createLeadDelivery({ pool, crm: demoCrm!, settings: config.demo, readiness: demoReadiness }) : undefined,
      raiseAlert: (code, detail) => raiseDemoAlert(pool, code, detail),
    })
    const maintenance: MaintenanceStep[] = [
      { name: 'founding-closures', run: () => processFoundingClosures(pool, config, adapter, { log }) },
      { name: 'founding-retries', run: () => processFoundingRetryRequests(pool, config, adapter) },
      { name: 'job-recoveries', run: () => processJobRecoveries(pool, adapter, { log }) },
      { name: 'cleaned-routes', run: () => retireCleanedRoutes(pool, config.tenantRegistryPath!) },
      { name: 'job-abandonments', run: () => processJobAbandonments(pool, adapter, { log }) },
      { name: 'onboarding-reconcile', run: () => reconcileOdooOnboardings(pool, config, adapter, log) },
      { name: 'commercial-scheduler', run: () => commercial.tick() },
      { name: 'demo', run: async () => {
        try { await demoReadiness.verify(stopping) } catch (error) { log('demo CRM readiness failed', error) }
        await demo.tick()
      } },
      ...(billingSourceRunner ? [{ name: 'billing-source', run: async () => billingSourceRunner.tick() }] : []),
      { name: 'restore-publication', run: () => dispatchRestorePublication(pool, loadSharedRuntimeConfig(config.sharedRuntimeConfigPath!), adapter, { runner: adapter.observeRestoreSubscription }) },
    ]
    // Its own loop, beside the job loop: a storage run can last minutes and must not hold back a backup, a restore or a reconfiguration.
    if (storageRunner) storageLoop = runTenantStorageLoop(pool, storageRunner, { signal, admission, log })
    await runSharedWorker({ pool, adapter, signal, admission, afterDispatch: createMaintenanceRunner(maintenance, { isStopping, log, now: Date.now }) })
  } finally {
    stopPruning?.()
    if (!admission.signal.aborted) controller.abort()
    await storageLoop?.catch(() => {})
    await scheduler?.usageIdle().catch(() => {})
    await billingSource?.idle().catch(() => {})
    await admission.drain()
    controller.abort()
    await pool.end()
  }
}

if (process.argv[1] && pathToFileURL(realpathSync(process.argv[1])).href === import.meta.url) await runSharedWorkerMain()
