// Real PostgreSQL: `workspace-maintenance` closes one workspace and opens it again, what waits meanwhile, and what goes on for every other
// workspace. It runs in a control database of its own. Gated on CONTROL_TEST_DATABASE_URL.
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { access, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Pool, type PoolClient } from 'pg'
import { riyadhDate, type Principal } from '@liwan/commercial-contracts'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { runEvaluatePass } from '../billing-source/evaluate-pass.js'
import { seedSubscription } from '../billing-source/__tests__/source-support.js'
import { MAPPING } from '../billing-source/__tests__/support.js'
import { changeAdminLogin } from '../commercial/admin-login.js'
import { workspaceMaintenance } from '../admin-cli/workspace-maintenance.js'
import { pushAiEntitlement } from '../commercial/ai-ledger.js'
import { processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { acceptInvitation, INVITATION_KIND, issueInvitation, sendInvitationOutbox } from '../commercial/invitations.js'
import { resendInvitation } from '../commercial/invitation-http.js'
import type { MailMessage } from '../commercial/mail-adapter.js'
import { acceptQuote, hasReachableManager } from '../commercial/orders.js'
import { recoverPaidFulfillment } from '../commercial/paid-fulfillment-recovery.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { generateRenewals } from '../commercial/renewals.js'
import { tenantReturnOrigin } from '../commercial/return-origin.js'
import { chargeSavedCards } from '../commercial/saved-card-charges.js'
import { createCommercialScheduler } from '../commercial/scheduler.js'
import { syncTenantStatus } from '../commercial/suspension.js'
import { deletionPrechecks } from '../commercial/tenant-deletion-plan.js'
import { requestDeletion } from '../commercial/tenant-deletion.js'
import { extendTrial } from '../commercial/trial.js'
import { pushTrialEndOn } from '../commercial/trial-checkout.js'
import { collectUsage, PER_TENANT_MS } from '../commercial/usage-collector.js'
import { sendVendorAlerts, VENDOR_ALERT_KIND } from '../commercial/vendor-alerts.js'
import { queueWorkspaceLookup, runWorkspaceLookups, WORKSPACE_LOOKUP_NOTICE_KIND } from '../commercial/workspace-lookup.js'
import type { Config } from '../config.js'
import { createPool, migrate, QUERY_LIMIT_MS, transaction } from '../db.js'
import { recordStatusPushed } from '../entitlements/lifecycle.js'
import { grantPermanentEntitlement } from '../entitlements/manual.js'
import { declareWriter, switchSource, type TenantSource } from '../entitlements/source.js'
import { insertRelease, markApplied } from '../entitlements/store.js'
import { moveVendorSuspension } from '../entitlements/vendor-suspension.js'
import { BACKUP_STOP_WAIT_MS, EFFECT_KILL_GRACE_MS } from '../shared/effect-channel.js'
import { WORKER_EFFECT_TIMEOUT_MS } from '../shared/internal-effect-protocol.js'
import { dispatchSharedOnce } from '../shared/job-dispatcher.js'
import { enqueueSharedJob } from '../shared/job-store.js'
import { runSharedJob } from '../shared/job-worker.js'
import { hostOperatorActor, publishRegistryMutation, recoverRegistry } from '../shared/registry-store.js'
import { CAPTURE_HEARTBEAT_MS } from '../shared/odoo-adapter.js'
import { DELETION_HEARTBEAT_MS } from '../shared/tenant-deletion-effects-runner.js'
import { changeHosting, exportTenant } from '../shared/tenant-move.js'
import { TENANT_STATUS_TIMEOUT_MS } from '../shared/tenant-status-runner.js'
import { claimTenantStorage, discoverTenantStorage, requestTenantStorage, runTenantStorageDue } from '../shared/tenant-storage.js'
import { approveOdooRestore } from '../shared/odoo-backup.js'
import { requestRestorePublication } from '../shared/restore-publication.js'
import type { SharedRuntimeConfig } from '../shared/runtime-config.js'
import { closeMaintenance, EFFECTS_OVER_AFTER_SECONDS, openMaintenance } from '../shared/workspace-maintenance.js'
import { maintenanceOpenSql } from '../shared/workspace-maintenance-read.js'
import { client as vendorApi, money, monthly, seedPaymentMethod, setup, url } from './commercial-helpers.js'
import { runAdminCli } from './helpers/admin-cli.js'
import { redateAuditEvents } from './helpers/audit-events.js'
import { RUNTIME_ROLE, roleUrl } from './helpers/control-roles.js'
import { heldAt } from './helpers/lock-race.js'
import { vendorAccount } from './helpers/vendor-session.js'

vi.setConfig({ testTimeout: 90_000 })

const who = { operator: 'cli:alice', reason: 'Restore to yesterday', dryRun: false }
const cliWho = ['--reason', who.reason, '--operator', 'alice']
const vendor = { issuer: vendorActorIssuer('maintenance-test'), actorUid: 7 }
const LOOKUP_KEY = 'lookup-test-key-'.repeat(4)
const HOUR_MS = 3_600_000
/** A route someone disabled for a reason of their own. */
const ROUTE_OFF = 'UPDATE shared_registry_bindings SET enabled=false,registry_revision=registry_revision+1 WHERE control_tenant_id=$1'
const ROUTE_ON = ROUTE_OFF.replace('enabled=false', 'enabled=true')
const hex = () => randomUUID().replaceAll('-', '')

type Workspace = { id: string; slug: string; host: string; database: string; customer: string }
type Paid = Workspace & { subscription: string; applied: string }

describe('the maintenance predicate', () => {
  it('takes a qualified column or a placeholder, and refuses a bare column, which would match every tenant', () => {
    for (const ok of ['t.id', 'c.tenant_id', '$1']) expect(maintenanceOpenSql(ok)).toContain(`control_tenant_id=${ok} `)
    for (const bad of ['id', 'control_tenant_id', 'open_maintenance.id', "'x'", '$1; DROP']) expect(() => maintenanceOpenSql(bad)).toThrow('tenant reference')
  })
})

describe('how long --on waits', () => {
  it('outlasts every effect a closed workspace may still have: one query before its start, its own limit and the time it has to stop', () => {
    const tails = [WORKER_EFFECT_TIMEOUT_MS + EFFECT_KILL_GRACE_MS, TENANT_STATUS_TIMEOUT_MS + EFFECT_KILL_GRACE_MS, PER_TENANT_MS + EFFECT_KILL_GRACE_MS,
      DELETION_HEARTBEAT_MS + QUERY_LIMIT_MS + EFFECT_KILL_GRACE_MS, CAPTURE_HEARTBEAT_MS + BACKUP_STOP_WAIT_MS]
    for (const tail of tails) expect(EFFECTS_OVER_AFTER_SECONDS * 1000).toBeGreaterThanOrEqual(QUERY_LIMIT_MS + tail)
  })
  it('is the number the operator is told', async () => {
    const operations = await readFile(new URL('../../../../deploy/control-plane/OPERATIONS.md', import.meta.url), 'utf8')
    expect(operations).toContain(`only ${EFFECTS_OVER_AFTER_SECONDS} seconds after the maintenance began`)
    expect(operations).toContain(`therefore waits ${EFFECTS_OVER_AFTER_SECONDS} seconds from the start of the maintenance`)
  })
})

describe.skipIf(!url)('workspace maintenance (requires CONTROL_TEST_DATABASE_URL)', () => {
  const name = `liwan_control_scratch_maint${hex().slice(0, 8)}`
  // One payment provider for the whole file: an attempt one test leaves is still known to the next one's reconciliation.
  const adapter = new SimulatorAdapter()
  let pool: Pool, runtimePool: Pool, runtimeUrl = '', root = '', registry = '', plan: { id: string }
  const databaseUrl = (database: string) => { const u = new URL(url!); u.pathname = `/${database}`; return u.toString() }
  async function onServer(sql: string) {
    const admin = new Pool({ connectionString: databaseUrl('postgres'), max: 1 })
    try { await admin.query(sql) } finally { await admin.end() }
  }

  beforeAll(async () => {
    await onServer(`CREATE DATABASE ${name}`)
    pool = createPool(databaseUrl(name), { max: 12 })
    await migrate(pool, { allowEmptyDatabase: true })
    const { version } = await setup(pool)
    const api = vendorApi(pool)
    expect((await api('POST', '/catalog/releases', { catalog_version: version, reason: 'Maintenance tests' })).status).toBe(201)
    const drafted = await api('POST', '/plans', { name: `Maintenance ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR', prices: [{ cadence: monthly, amount: money(10000) }], platform_limits: {},
      included_bundle_revision_ids: [], optional_bundle_revision_ids: [], included_extra_branches: 1, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }], extra_branches_limit: null,
      included_users: 1, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }],
      storage_prices: [{ cadence: monthly, amount: money(0) }], policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: 0, grace_days: 7, auto_suspend: true, auto_renew_allowed: true })
    const validated = await api('POST', `/plans/${drafted.body.id}/validate`, { edit_revision: 1, reason: 'Maintenance tests' })
    plan = (await api('POST', `/plans/${drafted.body.id}/publish`, { edit_revision: validated.body.edit_revision, reason: 'Maintenance tests' })).body
    await vendorAccount(pool, ['sales_manager', 'operations'], vendor.actorUid)
    runtimeUrl = await roleUrl(url!, RUNTIME_ROLE, name)
    runtimePool = createPool(runtimeUrl, { max: 4 })
    root = await realpath(await mkdtemp(join(tmpdir(), 'liwan-maintenance-')))
    registry = join(root, 'registry.json')
    // The registry never publishes empty, and every test has another workspace beside its own.
    await workspace()
  })
  afterAll(async () => {
    await runtimePool?.end(); await pool?.end()
    await onServer(`DROP DATABASE IF EXISTS ${name}`)
    if (root) await rm(root, { recursive: true, force: true })
  })
  beforeEach(() => { vi.spyOn(console, 'debug').mockImplementation(() => {}) })
  // What one test left waiting must not be picked by the next one's worker or scheduler.
  afterEach(async () => {
    vi.restoreAllMocks()
    await pool.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE state IN ('queued','running','needs_intervention')")
    await pool.query("UPDATE commercial_outbox SET status='done',processed_at=now() WHERE status='pending'")
    await pool.query('DELETE FROM tenant_deletion_steps'); await pool.query('DELETE FROM tenant_deletion_requests')
    for (const { control_tenant_id: tenantId } of (await pool.query('SELECT control_tenant_id FROM workspace_maintenance WHERE closed_at IS NULL')).rows) await off(tenantId)
  })

  const publishFile = () => recoverRegistry(pool, registry, hostOperatorActor(), 'Test registry')
  /** A served workspace with a customer: bound, routed, its first release applied and its status confirmed. */
  async function workspace(source: TenantSource = 'manual'): Promise<Workspace> {
    const id = randomUUID(), slug = `t${hex()}`, host = `w${hex().slice(0, 12)}.maint.test`, database = `liwan_scratch_${hex()}`, customer = randomUUID(), releaseId = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,'مساحة','saas','shared_managed',$2,true,'active')", [id, `shared-${slug}`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [id, slug, host, database])
    await pool.query('INSERT INTO shared_registry_hosts(host,control_tenant_id) VALUES($1,$2)', [host, id])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, `Company ${slug.slice(0, 8)}`, id, 'Manager', `${customer}@example.test`])
    if (source !== 'billing') await transaction(pool, async client => {
      await declareWriter(client, source)
      await client.query('INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,$2)', [id, source])
      await insertRelease(client, { id: releaseId, tenantId: id, source, revisionId: randomUUID(), entitlement: ENTITLEMENT })
      await markApplied(client, releaseId)
      await recordStatusPushed(client, id, 'active', null)
    })
    await pool.query('UPDATE shared_registry_state SET revision=revision+1')
    await publishFile()
    return { id, slug, host, database, customer }
  }
  const ENTITLEMENT = { modules: ['liwan_core'], features: { 'users.limit': 3, 'storage.limit_mb': 100, 'ai.balance.granted': 0, 'ai.allowance.trial': 0, 'ai.allowance.monthly': 0 }, digest: 'a'.repeat(64), compiler_version: '1' }
  /** A workspace billing feeds: its first order from a real plan is applied and paid. */
  async function subscribed(): Promise<Paid> {
    const w = await workspace('billing')
    const quote = await createQuoteForCustomer(pool, { customer_id: w.customer, request: { kind: 'new', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: 0, requested_users: 1, requested_storage_mb: 0 } })
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: 0, idempotency_key: randomUUID() },
      { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage'] } as unknown as Principal)
    await pool.query("UPDATE invoices SET status='paid' WHERE order_id=$1", [order.id])
    await pool.query("UPDATE orders SET payment_state='paid',fulfillment_state='applied' WHERE id=$1", [order.id])
    const { id: subscription, applied } = (await pool.query("UPDATE subscriptions SET tenant_id=$2,state='active',applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE customer_id=$1 RETURNING id,applied_revision_id AS applied", [w.customer, w.id])).rows[0]
    await pool.query("UPDATE commercial_outbox SET status='done' WHERE status='pending' AND aggregate_id=$1", [order.id])
    await recordStatusPushed(pool as unknown as PoolClient, w.id, 'active', null)
    return { ...w, subscription, applied }
  }
  /** A paid change of the subscription that waits for its delivery, with its paid invoice. */
  async function paidOrder(w: Paid): Promise<{ order: string; target: string }> {
    const order = randomUUID(), target = randomUUID(), revision = (await pool.query('SELECT max(revision)+1 AS n FROM subscription_revisions WHERE subscription_id=$1', [w.subscription])).rows[0].n
    const snapshot = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [w.applied])).rows[0].snapshot
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,$3,$4,$5)', [target, w.subscription, revision, { ...snapshot, entitlement: { ...snapshot.entitlement, digest: 'b'.repeat(64) } }, randomUUID()])
    await pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [w.subscription, target])
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,expected_applied_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent)
      VALUES($1,$2,$3,'change',$4,$5,$6,'paid','queued',$7,'test',100,'SAR',2)`, [order, w.customer, w.subscription, randomUUID(), target, w.applied, randomUUID()])
    await pool.query(`INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end)
      VALUES($1,$2,$3,$4,'change','paid','SAR',2,100,15,115,'2026-01-01','2027-01-01')`, [randomUUID(), w.customer, w.subscription, order])
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload) VALUES($1,'fulfillment.enqueue',$2,$3,$4)", [randomUUID(), order, target, { order_id: order }])
    return { order, target }
  }

  const on = (tenantId: string, over: Partial<typeof who> & { artifactAt?: string | null } = {}, from: Pool = pool) => openMaintenance(from, registry, { ...who, artifactAt: null, ...over, tenantId })
  const reopen = (tenantId: string, over: Partial<typeof who> & { outcome?: 'restored' | 'reopened' } = {}, from: Pool = pool) => closeMaintenance(from, registry, { ...who, outcome: 'reopened', ...over, tenantId })
  const off = async (...args: Parameters<typeof reopen>) => (await reopen(...args)).result
  const cli = (args: string[], env: Record<string, string | undefined> = {}) => runAdminCli(['workspace-maintenance', ...args], { databaseUrl: runtimeUrl, installationId: 'cli-maintenance-test', env: { LIWAN_TENANCY_MODE: 'shared', LIWAN_TENANT_REGISTRY_PATH: registry, ...env } })
  /** Lets SECONDS pass for every open maintenance, by the only clock that counts: the database's. */
  const timePasses = async (seconds: number) => { await pool.query('UPDATE workspace_maintenance SET opened_at=opened_at-make_interval(secs => $1) WHERE closed_at IS NULL', [seconds]) }
  /** The command in this process as the runtime role, its wait replaced; what it says as `admin.ts` prints it, and how long it asked to wait. */
  async function command(args: string[], wait: (seconds: number) => Promise<void> = timePasses) {
    const waited: number[] = []
    let stdout = ''
    const context = { pool: runtimePool, config: { tenantRegistryPath: registry } as Config, out: (line: string) => { stdout += `${line}\n` }, wait: async (seconds: number) => { waited.push(seconds); await wait(seconds) } }
    try { await workspaceMaintenance(context, args) } catch (error) { return { code: 1, stdout, stderr: `${(error as Error).message}\n`, waited } }
    return { code: 0, stdout, stderr: '', waited }
  }
  /** A wait asked for this soon after the maintenance began, on a machine that may be busy. */
  const isWhole = (seconds: number) => seconds > EFFECTS_OVER_AFTER_SECONDS - 30 && seconds <= EFFECTS_OVER_AFTER_SECONDS
  const waiting = (w: Workspace, seconds: number) => `waiting ${seconds} seconds: what was started in tenant ${w.id} before its route was closed may still be running, do not touch its database yet\n`
  const nowClosed = (w: Workspace) => `tenant ${w.id} is now closed for maintenance\n${HOST_CHECK}`
  const HOST_CHECK = 'before you touch its database, check on the host that no effect is running (deploy/control-plane/OPERATIONS.md, "Before the database is switched")\n'
  const published = async () => JSON.parse(await readFile(registry, 'utf8')) as { snapshotRevision: number; targets: Record<string, unknown>[] }
  const publishedTarget = async (w: Workspace) => (await published()).targets.find(target => target.tenantId === w.slug)
  const binding = async (w: Workspace) => (await pool.query('SELECT enabled,retired,registry_revision::int AS revision FROM shared_registry_bindings WHERE control_tenant_id=$1', [w.id])).rows[0]
  const rows = async (w: Workspace) => (await pool.query('SELECT operator,reason,artifact_at,closed_at IS NULL AS open,outcome FROM workspace_maintenance WHERE control_tenant_id=$1 ORDER BY opened_at', [w.id])).rows
  const audits = async (w: Workspace) => (await pool.query("SELECT actor,action,reason FROM audit_events WHERE subject=$1 AND action LIKE 'workspace_maintenance.%' ORDER BY created_at", [w.id])).rows
  const jobs = async (w: Workspace) => (await pool.query("SELECT id,state,payload FROM shared_jobs WHERE control_tenant_id=$1 AND state<>'failed' ORDER BY created_at,id", [w.id])).rows as { id: string; state: string; payload: any }[]
  const exists = (path: string) => access(path).then(() => true, () => false)
  const noBarrier = async () => expect(await Promise.all([exists(`${registry}.pending`), exists(`${registry}.publisher-lock`)])).toEqual([false, false])

  /** Every row of every table and the published file, to prove that a command changed nothing. */
  async function dump() {
    const tables = (await pool.query("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")).rows.map(row => row.tablename as string)
    const found: Record<string, string[]> = {}
    for (const table of tables) found[table] = (await pool.query(`SELECT to_jsonb(t)::text AS row FROM "${table}" t ORDER BY 1`)).rows.map(row => row.row)
    return found
  }
  async function unchangedBy(action: () => Promise<unknown>) {
    const before = await dump(), file = await readFile(registry, 'utf8')
    await action()
    expect(await dump()).toEqual(before)
    expect(await readFile(registry, 'utf8')).toBe(file)
    await noBarrier()
  }

  /** A worker whose workspaces answer every reconfiguration as asked; `ran` lists the jobs it handed to one. */
  function worker() {
    const ran: SharedReconfigureJob[] = []
    const subscriptionRunner = async ({ job }: { job: SharedReconfigureJob }) => {
      ran.push(job)
      return { order_id: job.authority.order_id, tenant_id: job.binding.database, database: job.binding.database, target_revision_id: job.authority.target_revision_id,
        observed_entitlement_digest: job.authority.entitlement.digest, observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [], root_company_id: 1 }
    }
    const adapter = { observe: async () => ({ state: 'unknown' }), applyFenced: async () => {}, subscriptionRunner } as never
    /** Dispatches until nothing is left to pick. */
    const drain = async () => { for (let pass = 0; pass < 50; pass++) if ((await dispatchSharedOnce(pool, adapter)).state === 'idle') return; throw new Error('the queue never emptied') }
    return { ran, adapter, drain, of: (w: Workspace) => ran.filter(job => job.controlTenantId === w.id) }
  }
  /** The pool, except that the process dies right after its COMMIT: the rows stand and nothing after them runs. */
  const diesAfterCommit = () => ({ connect: async () => {
    const client = await pool.connect(), query = client.query
    client.query = (async (...args: unknown[]) => {
      const result = await Reflect.apply(query, client, args)
      if (args[0] === 'COMMIT') { client.query = query; throw new Error('killed') }
      return result
    }) as PoolClient['query']
    return client
  } }) as unknown as Pool
  /** The onboarding it came from, which is over: the database opens the route of an onboarded workspace only beside its verified provision job. */
  async function onboarded(w: Workspace) {
    const job = randomUUID(), digest = 'a'.repeat(64)
    await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,receipt) VALUES($1,$2,'provision',$3,$4,'issuer',1,'Provision','verified',$5)`,
      [job, w.id, { operation: 'provision', binding: { tenantId: w.slug, database: w.database, filestore: w.database, registryRevision: 0 } }, digest, { payloadDigest: digest }])
    await pool.query(`INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,job_id,job_digest,stage)
      VALUES($1,$1,'issuer',1,$2,'Manager',$7,$3,$4,$5,$6,$2,'active')`, [w.id, digest, w.host, w.slug, w.database, job, `${w.customer}@example.test`])
  }
  const insertJob = (w: Workspace, state: string) => pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state)
    VALUES($1,$2,$3,$4,repeat('a',64),'test',1,'In flight',$5)`, [randomUUID(), w.id, randomUUID(), { operation: 'reconfigure', authority: {} }, state])
  const insertDeletion = (w: Workspace, state: 'requested' | 'due') => state === 'requested'
    ? pool.query("INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by) VALUES($1,$2,'requested',now(),'t')", [randomUUID(), w.customer])
    : pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,renewal_outcome,renewal_refusal)
      VALUES($1,$2,'due',now(),'t',now(),'t',now(),now(),now(),'not_cancellable','no_subscription')`, [randomUUID(), w.customer])
  const invite = (w: Workspace) => issueInvitation(pool, { customer_id: w.customer, tenant_id: w.id, ttl_seconds: 3600 })
  const origins = () => tenantReturnOrigin(pool, ['https://*.maint.test'])
  const mailbox = () => { const sent: MailMessage[] = []; return { sent, mail: { send: async (m: MailMessage) => { sent.push(m); return { accepted: true, provider_message_id: 'p' } } } as never } }

  describe('--on', () => {
    it.each<[string, string, (w: Workspace) => Promise<unknown>]>([
      ['tenant_hosted_elsewhere', 'the customer hosts it', w => pool.query("UPDATE tenants SET hosting_model='customer_hosted' WHERE id=$1", [w.id])],
      ['workspace_deletion_open', 'its deletion is requested', w => insertDeletion(w, 'requested')],
      ['workspace_deletion_open', 'its deletion is due', w => insertDeletion(w, 'due')],
      ['tenant_retiring', 'its binding is retired', w => pool.query('UPDATE shared_registry_bindings SET enabled=false,retired=true,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [w.id])],
      ['tenant_not_active', 'it needs intervention', w => pool.query("UPDATE tenants SET status='needs_intervention' WHERE id=$1", [w.id])],
      ['tenant_not_active', 'it is not a SaaS workspace', w => pool.query("UPDATE tenants SET commercial_mode='non_saas' WHERE id=$1", [w.id])],
      ['tenant_binding_unavailable', 'someone else disabled its route', w => pool.query(ROUTE_OFF, [w.id])],
      ['tenant_job_open', 'a job is queued', w => insertJob(w, 'queued')],
      ['tenant_job_open', 'a job is running', w => insertJob(w, 'running')],
      ['tenant_job_open', 'a restored copy waits for its route', async w => {
        const backup = randomUUID(), approval = randomUUID()
        await pool.query("INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by) VALUES($1,$2,$3,$4,$4,'{}',$5,$5,'fixture','verified','test')", [backup, w.id, w.slug, w.database, 'a'.repeat(64)])
        await pool.query("INSERT INTO shared_restore_approvals(id,backup_id,control_tenant_id,target_database,reason,expires_at) VALUES($1,$2,$3,$4,'Approved restore',now()+interval '1 hour')", [approval, backup, w.id, `liwan_scratch_${hex()}`])
        await pool.query("INSERT INTO shared_restore_publications(approval_id,control_tenant_id,runtime_scope,issuer,actor_uid,reason) VALUES($1,$2,'scope','test',7,'Publish it')", [approval, w.id])
      }],
      ['tenant_job_needs_intervention', 'a job needs an operator', w => insertJob(w, 'needs_intervention')],
      ['tenant_storage_run_open', 'a storage run is due', w => pool.query('INSERT INTO tenant_storage(control_tenant_id) VALUES($1)', [w.id])],
    ])('refuses with %s when %s, on a dry run too: no row, no published change, no barrier', async (code, _why, breakIt) => {
      const w = await workspace()
      await breakIt(w)
      await unchangedBy(async () => { for (const dryRun of [true, false]) await expect(on(w.id, { dryRun })).rejects.toMatchObject({ code }) })
    })

    it('refuses an unknown tenant and one without a binding', async () => {
      const unbound = randomUUID()
      await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,'Unbound','saas','shared_managed',$2,true,'active')", [unbound, `m-${unbound}`])
      await unchangedBy(async () => {
        await expect(on(randomUUID())).rejects.toMatchObject({ code: 'tenant_not_found' })
        await expect(on(unbound)).rejects.toMatchObject({ code: 'tenant_binding_unavailable' })
      })
    })

    it('refuses while a status push holds the workspace', async () => {
      const w = await workspace(), pushing = await pool.connect()
      try {
        await pushing.query('SELECT pg_advisory_lock(hashtextextended($1,0))', [`tenant-status:${w.id}`])
        await unchangedBy(() => expect(on(w.id)).rejects.toMatchObject({ code: 'tenant_status_push_running' }))
      } finally { await pushing.query('SELECT pg_advisory_unlock_all()'); pushing.release() }
      expect(await on(w.id)).toMatchObject({ result: 'closed' })
    })

    it('refuses while an accepted invitation sets a password in the workspace, and closes it once that ended', async () => {
      const w = await workspace(), other = await workspace()
      await invite(w); await invite(other)
      const token = (await pool.query("SELECT o.payload->>'token' AS token FROM commercial_outbox o JOIN admin_invitations i ON i.id::text=o.aggregate_id WHERE i.tenant_id=$1", [w.id])).rows[0].token
      let started!: () => void, finish!: () => void
      const running = new Promise<void>(resolve => { started = resolve }), finished = new Promise<void>(resolve => { finish = resolve })
      const accepted = acceptInvitation(pool, { token, password: 'a long enough password', tenant_id: w.id, setPassword: async () => { started(); await finished } })
      await running
      try {
        await expect(on(w.id)).rejects.toMatchObject({ code: 'tenant_admin_password_running' })
        expect(await on(other.id)).toMatchObject({ result: 'closed' })
      } finally { finish() }
      expect(await accepted).toMatchObject({ tenant_id: w.id })
      expect(await on(w.id)).toMatchObject({ result: 'closed' })
    })

    it('says to run the command again for each refusal that passes by itself, and leaves the others as they are', async () => {
      const w = await workspace(), holder = await pool.connect()
      const refusal = async () => { const { code, stdout, stderr } = await cli([w.id, '--on', ...cliWho]); expect([code, stdout]).toEqual([1, '']); return stderr }
      const again = '; nothing was changed, run the same command again\n'
      try {
        await unchangedBy(async () => {
          await holder.query('SELECT pg_advisory_lock(hashtextextended($1,0))', [`tenant-status:${w.id}`])
          expect(await refusal()).toBe(`tenant_status_push_running: the workspace's status is being pushed${again}`)
          await holder.query('SELECT pg_advisory_unlock_all()')
        })
        await invite(w)
        await unchangedBy(async () => {
          await holder.query('BEGIN'); await holder.query('SELECT 1 FROM admin_invitations WHERE tenant_id=$1 FOR UPDATE', [w.id])
          expect(await refusal()).toBe(`tenant_admin_password_running: an administrator's password is being set in the workspace${again}`)
          await holder.query('ROLLBACK')
        })
        await writeFile(`${registry}.publisher-lock`, '{}')
        try { expect(await refusal()).toBe(`registry_lock_unavailable: the registry is being published${again}`) } finally { await rm(`${registry}.publisher-lock`) }
      } finally { await holder.query('SELECT pg_advisory_unlock_all()'); holder.release() }
      await insertJob(w, 'needs_intervention')
      expect(await refusal()).toBe('tenant_job_needs_intervention\n')
      expect(await rows(w)).toEqual([])
    })

    it('says tenant_busy when another transaction holds the tenant, with nothing written, and works when it is run again', async () => {
      const w = await workspace(), holder = await pool.connect()
      try {
        await holder.query('BEGIN')
        await holder.query('SELECT 1 FROM tenants WHERE id=$1 FOR SHARE', [w.id])
        await unchangedBy(async () => {
          const refused = await cli([w.id, '--on', ...cliWho])
          expect(refused).toMatchObject({ code: 1, stdout: '' })
          expect(refused.stderr).toBe('tenant_busy: another process is working on this tenant; nothing was changed, run the same command again\n')
          expect(await rows(w)).toEqual([])
          expect(await publishedTarget(w)).toMatchObject({ enabled: true, registryRevision: 1 })
        })
      } finally { await holder.query('ROLLBACK'); holder.release() }
      const closed = await command([w.id, '--on', ...cliWho])
      expect(closed).toMatchObject({ code: 0, stderr: '', stdout: waiting(w, closed.waited[0]!) + nowClosed(w) })
    })
  })

  describe('the command', () => {
    it('closes and opens one workspace, says so, records who and why literally, and changes nothing when it is repeated', async () => {
      const w = await workspace(), other = await workspace()
      const reason = `O'Brien"; DROP TABLE workspace_maintenance; -- $1 %s`
      const say = ['--reason', reason, '--operator', 'alice'], artifact = '2026-12-23T03:00:00+03:00'
      const tenant = () => pool.query('SELECT to_jsonb(t) AS t,(SELECT to_jsonb(s)-\'status_pushed\'-\'status_pending_since\' FROM entitlement_state s WHERE s.control_tenant_id=t.id) AS s FROM tenants t WHERE t.id=$1', [w.id]).then(r => r.rows[0])
      const before = await tenant(), revision = (await published()).snapshotRevision

      await unchangedBy(async () => {
        expect(await cli([w.id, '--off', ...say])).toEqual({ code: 0, stderr: '', stdout: `no open maintenance: tenant ${w.id}\n` })
        expect(await cli([w.id, '--on', '--artifact-time', artifact, ...say, '--dry-run'])).toEqual({ code: 0, stderr: '', stdout: `dry run: tenant ${w.id} would be closed for maintenance\n` })
      })
      const closed = await command([w.id, '--on', '--artifact-time', artifact, ...say])
      expect(closed).toMatchObject({ code: 0, stderr: '', stdout: waiting(w, closed.waited[0]!) + nowClosed(w) })
      expect(await rows(w)).toEqual([{ operator: 'cli:alice', reason, artifact_at: new Date(artifact), open: true, outcome: null }])
      expect(await binding(w)).toEqual({ enabled: false, retired: false, revision: 2 })
      expect((await published()).snapshotRevision).toBe(revision + 1)
      expect(await publishedTarget(w)).toMatchObject({ enabled: false, retired: false, host: w.host, database: w.database })
      expect(await publishedTarget(other)).toMatchObject({ enabled: true, registryRevision: 1 })
      await noBarrier()

      await unchangedBy(async () => {
        const again = await cli([w.id, '--on', '--reason', 'Another reason', '--operator', 'bob'])
        expect(again).toMatchObject({ code: 0, stderr: '' })
        expect(again.stdout).toMatch(new RegExp(`^already closed for maintenance: tenant ${w.id}, since \\d{4}-\\d\\d-\\d\\dT[\\d:.]+Z by cli:alice: O'Brien`))
        expect(again.stdout).toContain(reason)
        expect(again.stdout.endsWith(`\n${HOST_CHECK}`)).toBe(true)
        expect(await cli([w.id, '--off', '--outcome', 'restored', ...say, '--dry-run'])).toEqual({ code: 0, stderr: '', stdout: `dry run: tenant ${w.id} would be open again (restored)\n` })
      })
      expect(await cli([w.id, '--off', '--outcome', 'restored', ...say])).toEqual({ code: 0, stderr: '', stdout: `tenant ${w.id} is open again (restored)\n` })
      expect(await rows(w)).toEqual([{ operator: 'cli:alice', reason, artifact_at: new Date(artifact), open: false, outcome: 'restored' }])
      expect(await binding(w)).toEqual({ enabled: true, retired: false, revision: 3 })
      expect(await publishedTarget(w)).toMatchObject({ enabled: true, registryRevision: 3 })
      expect(await tenant()).toEqual(before)
      expect(await audits(w)).toEqual([{ actor: 'cli:alice', action: 'workspace_maintenance.opened', reason }, { actor: 'cli:alice', action: 'workspace_maintenance.closed', reason }])
      expect((await pool.query('SELECT issuer,actor_uid::int,reason FROM shared_registry_audit WHERE control_tenant_id=$1', [w.id])).rows).toEqual([1, 2].map(() => ({ issuer: 'operator', actor_uid: 0, reason })))
      await unchangedBy(async () => { expect(await off(w.id)).toBe('unchanged') })
      // It can be closed again, and the first maintenance stays as history.
      expect(await on(w.id)).toMatchObject({ result: 'closed' }); expect(await off(w.id)).toBe('opened')
      expect(await rows(w)).toMatchObject([{ outcome: 'restored' }, { outcome: 'reopened', artifact_at: null }])
    })

    it('--on reports success only after the wait, and holds no connection, transaction or lock during it', async () => {
      const w = await workspace()
      let during = -1
      const done = await command([w.id, '--on', ...cliWho], async seconds => {
        expect(await publishedTarget(w)).toMatchObject({ enabled: false })
        await noBarrier()
        expect(runtimePool.idleCount).toBe(runtimePool.totalCount)
        during = (await pool.query("SELECT count(*)::int AS n FROM pg_stat_activity a WHERE a.datname=current_database() AND a.pid<>pg_backend_pid() AND (a.state LIKE 'idle in transaction%' OR EXISTS (SELECT 1 FROM pg_locks l WHERE l.pid=a.pid AND l.locktype='advisory'))")).rows[0].n
        await timePasses(seconds)
      })
      expect(during).toBe(0)
      expect(done).toMatchObject({ code: 0, stderr: '', stdout: waiting(w, done.waited[0]!) + nowClosed(w) })
      expect(done.waited.map(isWhole)).toEqual([true])
    })

    it('a wait that ends early by the database\'s clock goes on for the rest', async () => {
      const w = await workspace()
      let first = true
      const { code, waited } = await command([w.id, '--on', ...cliWho], async seconds => { await timePasses(first ? seconds - 60 : seconds); first = false })
      expect(code).toBe(0)
      expect(waited).toHaveLength(2)
      expect(isWhole(waited[0]!)).toBe(true)
      expect(waited[1]).toBeGreaterThan(30)
      expect(waited[1]).toBeLessThanOrEqual(60)
    })

    it('a repeat of an --on that was killed while it waited waits for what is left, and a dry run for nothing', async () => {
      const w = await workspace()
      const killed = await command([w.id, '--on', ...cliWho], async () => { throw new Error('killed') })
      expect(killed).toMatchObject({ code: 1, stdout: waiting(w, killed.waited[0]!), stderr: 'killed\n' })
      await timePasses(100)
      expect(await command([w.id, '--on', ...cliWho, '--dry-run'])).toMatchObject({ code: 0, waited: [] })
      const again = await command([w.id, '--on', ...cliWho])
      expect(again).toMatchObject({ code: 0, stderr: '' })
      expect(again.waited).toHaveLength(1)
      expect(again.waited[0]).toBeGreaterThan(EFFECTS_OVER_AFTER_SECONDS - 130)
      expect(again.waited[0]).toBeLessThanOrEqual(EFFECTS_OVER_AFTER_SECONDS - 100)
      expect(again.stdout).toContain(waiting(w, again.waited[0]!))
      expect(await rows(w)).toHaveLength(1)
    })

    it('reports no success when the maintenance was ended while it waited, even when another one is open by then', async () => {
      const w = await workspace()
      for (const reopened of [false, true]) {
        const ended = await command([w.id, '--on', ...cliWho], async seconds => { await off(w.id); if (reopened) await on(w.id, { operator: 'cli:bob' }); await timePasses(seconds) })
        expect(ended).toMatchObject({ code: 1, stdout: waiting(w, ended.waited[0]!),
          stderr: 'workspace_maintenance_ended: someone ended this maintenance while the command waited; do not touch the database, run the same command again to close the workspace\n' })
      }
    })

    it('waits by a timer of that many seconds when nothing replaces it', async () => {
      const w = await workspace(), said: string[] = [], real = globalThis.setTimeout, waits: number[] = []
      vi.spyOn(globalThis, 'setTimeout').mockImplementation(((run: (...args: unknown[]) => void, ms?: number, ...args: unknown[]) => {
        if (ms === undefined || !isWhole(ms / 1000)) return real(run, ms, ...args)
        waits.push(ms)
        return real(() => { void timePasses(ms / 1000).then(() => run()) }, 0)
      }) as typeof setTimeout)
      await workspaceMaintenance({ pool: runtimePool, config: { tenantRegistryPath: registry } as Config, out: line => said.push(line) }, [w.id, '--on', ...cliWho])
      expect(waits).toHaveLength(1)
      expect(said.join('\n') + '\n').toBe(waiting(w, waits[0]! / 1000) + nowClosed(w))
    })

    it('refuses a mistyped command before it touches anything', async () => {
      const w = await workspace()
      await unchangedBy(async () => {
        for (const [args, message] of [
          [[w.id], 'exactly one of --on and --off required'], [[w.id, '--on', '--off'], 'exactly one of --on and --off required'], [[w.id, '--on', '--on'], '--on given twice'],
          [[w.id, '--on', '--outcome', 'restored'], '--outcome belongs to --off'], [[w.id, '--off', '--artifact-time', '2026-12-23T00:00:00Z'], '--artifact-time belongs to --on'],
          [[w.id, '--on', '--artifact-time', 'yesterday'], '--artifact-time takes an ISO 8601 time with its zone'], [[w.id, '--off', '--outcome', 'lost'], '--outcome restored|reopened required'], [['x', '--on'], 'UUID required'],
        ] as [string[], string][]) expect(await cli([...args, ...cliWho])).toEqual({ code: 1, stdout: '', stderr: `${message}\n` })
        expect(await cli([w.id, '--on', ...cliWho], { LIWAN_TENANT_REGISTRY_PATH: undefined })).toMatchObject({ code: 1, stderr: 'registry_unavailable: LIWAN_TENANT_REGISTRY_PATH is not configured\n' })
      })
    })

    it('counts the characters of a reason as the table does: an emoji is one, so an emoji and a letter are too few and a thousand emojis are not too many', async () => {
      const w = await workspace(), say = (reason: string) => command([w.id, '--on', '--reason', reason, '--operator', 'alice'])
      await unchangedBy(async () => {
        for (const reason of ['\u{1F600}a', ' \u{1F600}\u{1F600} ', '\u{1F600}'.repeat(1001)]) expect(await say(reason)).toMatchObject({ code: 1, stdout: '', stderr: 'reason of 3-1000 characters required\n' })
      })
      for (const reason of ['\u{1F600}ab', '\u{1F600}'.repeat(1000)]) {
        expect(await say(reason)).toMatchObject({ code: 0, stderr: '' })
        expect((await rows(w)).at(-1)).toMatchObject({ reason, open: true })
        await off(w.id)
      }
    })

    it('--off does not open a route that someone else disabled', async () => {
      const w = await workspace()
      await pool.query(ROUTE_OFF, [w.id])
      await unchangedBy(async () => { expect(await off(w.id)).toBe('unchanged') })
    })

    it('two operators at once: one closes it, the other finds it closed or is told the registry is being published', async () => {
      const w = await workspace()
      const results = await Promise.allSettled([on(w.id), on(w.id, { operator: 'cli:bob' })])
      expect(results.filter(r => r.status === 'fulfilled' && r.value.result === 'closed')).toHaveLength(1)
      for (const r of results) if (r.status === 'rejected') expect(r.reason.message).toBe('registry_lock_unavailable')
      expect(await rows(w)).toHaveLength(1)
      expect(await binding(w)).toMatchObject({ enabled: false, revision: 2 })
      await noBarrier()
    })

    it('a death after the commit and before the file: the file says open until registry-recover publishes what was committed, both ways', async () => {
      const w = await workspace()
      await expect(on(w.id, {}, diesAfterCommit())).rejects.toThrow('killed')
      expect(await rows(w)).toMatchObject([{ open: true }])
      expect(await publishedTarget(w)).toMatchObject({ enabled: true })
      await expect(on(w.id)).rejects.toMatchObject({ code: 'registry_publication_incomplete' })
      await publishFile()
      expect(await publishedTarget(w)).toMatchObject({ enabled: false, registryRevision: 2 })
      expect(await on(w.id)).toMatchObject({ result: 'unchanged' })

      await expect(off(w.id, {}, diesAfterCommit())).rejects.toThrow('killed')
      await expect(off(w.id)).rejects.toMatchObject({ code: 'registry_publication_incomplete' })
      await publishFile()
      expect(await publishedTarget(w)).toMatchObject({ enabled: true, registryRevision: 3 })
      expect(await off(w.id)).toBe('unchanged')
    })
  })

  describe('against the claim of a job', () => {
    it('gives up when the claim holds the job lock and wants the tenant row, and the claim goes on', async () => {
      const w = await workspace(), { ran, adapter } = worker()
      await transaction(pool, client => pushAiEntitlement(client, w.customer))
      const id = (await jobs(w))[0]!.id
      const { held, reached, release } = heldAt(pool, "UPDATE shared_jobs SET state='running'")
      const claim = runSharedJob({ connect: held.connect, query: pool.query.bind(pool) } as never, id, adapter)
      await reached
      const started = Date.now()
      await expect(on(w.id)).rejects.toMatchObject({ code: 'tenant_busy' })
      expect(Date.now() - started).toBeLessThan(1_000)
      release()
      expect(await claim).toMatchObject({ state: 'verified' })
      expect(ran).toHaveLength(1)
      await noBarrier()
    })

    /** Races `work` (a job is queued, then claimed) with `--on` round after round. Each round ends refused, or closed with no job; the worker's side never loses a deadlock. */
    async function race(rounds: number, w: Workspace, work: () => Promise<unknown>, tolerated: string[]) {
      const outcomes: Record<string, number> = {}
      for (let round = 0; round < rounds; round++) {
        const later = () => new Promise(resolve => setTimeout(resolve, Math.random() * 12))
        const [worked, closed] = await Promise.allSettled([later().then(work), later().then(() => on(w.id))])
        if (worked.status === 'rejected') expect(tolerated, `round ${round}: ${worked.reason?.code} ${worked.reason?.message}`).toContain(worked.reason.message)
        const outcome = closed.status === 'fulfilled' ? closed.value.result : closed.reason.code
        expect(['closed', 'tenant_busy', 'tenant_job_open', 'tenant_job_needs_intervention'], `round ${round}: ${closed.status === 'rejected' && closed.reason.message}`).toContain(outcome)
        outcomes[outcome] = (outcomes[outcome] ?? 0) + 1
        if (outcome === 'closed') {
          expect((await jobs(w)).filter(job => job.state !== 'verified'), `round ${round}`).toEqual([])
          await off(w.id)
        }
        await pool.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE control_tenant_id=$1 AND state<>'verified'", [w.id])
      }
      expect(outcomes.closed, JSON.stringify(outcomes)).toBeGreaterThan(0)
      expect(rounds - outcomes.closed!, JSON.stringify(outcomes)).toBeGreaterThan(0)
      await noBarrier()
    }

    it('a backup, 200 rounds', async () => {
      vi.spyOn(console, 'error').mockImplementation(() => {})
      const w = await workspace(), { adapter } = worker()
      await race(200, w, async () => {
        await enqueueSharedJob(pool, w.id, vendor, { schemaVersion: 1, operation: 'backup', requestId: randomUUID() }, 'Back it up')
        await dispatchSharedOnce(pool, adapter)
      }, ['tenant_unavailable'])
    }, 300_000)

    it('a reconfiguration, 200 rounds', async () => {
      const w = await workspace(), { adapter } = worker()
      await race(200, w, async () => {
        await transaction(pool, client => pushAiEntitlement(client, w.customer))
        await dispatchSharedOnce(pool, adapter)
      }, [])
    }, 300_000)
  })

  // Each source of work: while the workspace is closed the source keeps the work and no job row exists; after `--off` the job appears and runs once.
  describe('work asked for while it is closed', () => {
    const outbox = async (order: string) => (await pool.query("SELECT status,attempts,payload->>'reason' AS reason FROM commercial_outbox WHERE aggregate_id=$1 AND kind='fulfillment.enqueue'", [order])).rows
    const orderRow = async (order: string) => (await pool.query('SELECT payment_state,fulfillment_state,cancelled,fulfillment_retries,fulfillment_retry_at FROM orders WHERE id=$1', [order])).rows[0]
    const refundsOf = async (order: string) => ({
      notes: (await pool.query('SELECT 1 FROM invoice_adjustments a JOIN invoices i ON i.id=a.invoice_id WHERE i.order_id=$1', [order])).rowCount,
      refunds: (await pool.query("SELECT 1 FROM commercial_outbox WHERE aggregate_id=$1 AND kind='reconcile.refund'", [order])).rowCount,
    })
    /** The fulfilment and recovery passes of `count` ticks, `aged` hours after the order was paid. */
    async function passes(count: number, order: string, aged: number) {
      await pool.query('UPDATE orders SET created_at=now()-make_interval(hours => $2) WHERE id=$1', [order, aged])
      await pool.query('UPDATE commercial_outbox SET created_at=now()-make_interval(hours => $2) WHERE aggregate_id=$1', [order, aged])
      for (let pass = 0; pass < count; pass++) {
        await processFulfillmentOutbox(pool, { limit: 100 })
        await recoverPaidFulfillment(pool, new Date())
        // The backoff of a counted attempt passes at once; a released row is due as it is.
        await pool.query("UPDATE commercial_outbox SET next_attempt_at=now() WHERE aggregate_id=$1 AND status='pending'", [order])
      }
    }

    it('B1: a paid order waits through more passes than its attempts allow and past 72 hours, uncounted and unrefunded, and is delivered exactly once after --off', async () => {
      const w = await subscribed(), { drain, of } = worker()
      await on(w.id)
      const { order, target } = await paidOrder(w)
      for (const hours of [6, 80]) {
        await passes(15, order, hours)
        expect(await outbox(order)).toEqual([{ status: 'pending', attempts: 0, reason: 'workspace_maintenance' }])
        expect(await orderRow(order)).toEqual({ payment_state: 'paid', fulfillment_state: 'queued', cancelled: false, fulfillment_retries: 0, fulfillment_retry_at: null })
        expect(await refundsOf(order)).toEqual({ notes: 0, refunds: 0 })
        expect(await jobs(w)).toEqual([])
      }
      await off(w.id)
      expect(await jobs(w)).toEqual([])
      await passes(3, order, 80)
      expect((await jobs(w)).map(job => job.payload.binding.registryRevision)).toEqual([3])
      await drain(); await passes(3, order, 80); await drain()
      expect(of(w).map(job => job.authority.order_id)).toEqual([order])
      expect(await orderRow(order)).toMatchObject({ payment_state: 'paid', fulfillment_state: 'applied', cancelled: false })
      expect((await pool.query('SELECT applied_revision_id AS id FROM subscriptions WHERE id=$1', [w.subscription])).rows[0].id).toBe(target)
      expect(await refundsOf(order)).toEqual({ notes: 0, refunds: 0 })
    })

    it('B1: a paid order stuck for any other reason is still failed after its attempts and refunded, with no maintenance and after one', async () => {
      const w = await subscribed()
      await on(w.id)
      const { order } = await paidOrder(w)
      await passes(12, order, 6)
      await off(w.id)
      // Its route is off for a reason of its own now.
      await pool.query(ROUTE_OFF, [w.id])
      await passes(9, order, 6)
      expect(await outbox(order)).toEqual([{ status: 'pending', attempts: 9, reason: 'workspace_maintenance' }])
      expect(await refundsOf(order)).toEqual({ notes: 0, refunds: 0 })
      await passes(2, order, 6)
      expect(await outbox(order)).toMatchObject([{ status: 'failed' }])
      expect(await orderRow(order)).toMatchObject({ payment_state: 'refund_pending', fulfillment_state: 'failed', cancelled: true })
      expect(await refundsOf(order)).toEqual({ notes: 1, refunds: 1 })
    })

    it('an entitlement of the Liwan instance is held on its subscription row and becomes one job', async () => {
      const w = await workspace('billing_source'), { drain, of } = worker(), log = vi.fn(), id = Math.floor(Math.random() * 1e12) + 1
      const evaluate = () => runEvaluatePass(pool, { ctx: { mapping: MAPPING, now: () => new Date() }, log })
      const hold = async () => (await pool.query('SELECT hold,delivery_attempts FROM billing_source_subscriptions WHERE subscription_id=$1', [id])).rows[0]
      await on(w.id)
      await seedSubscription(pool, { id, tenantId: w.id, lines: [{ product_code: 'APP-CRM', quantity: 1, free_until: null }] })
      for (let pass = 0; pass < 12; pass++) await evaluate()
      expect(await hold()).toEqual({ hold: 'tenant_unavailable', delivery_attempts: 0 })
      expect(await jobs(w)).toEqual([])
      expect((await pool.query("SELECT 1 FROM billing_source_issues WHERE subject=$1", [`subscription:${id}`])).rowCount).toBe(0)
      await off(w.id)
      await evaluate(); await evaluate()
      expect((await jobs(w)).map(job => job.payload.binding.registryRevision)).toEqual([3])
      await drain(); await evaluate(); await drain()
      expect(of(w)).toHaveLength(1)
      expect(await hold()).toEqual({ hold: null, delivery_attempts: 0 })
      expect(log).not.toHaveBeenCalled()
    })

    it('an AI balance stays in the ledger and the sweep of the next observation queues its push', async () => {
      const w = await workspace(), { drain, of } = worker()
      await on(w.id)
      expect(await transaction(pool, client => pushAiEntitlement(client, w.customer))).toBe(false)
      expect(await jobs(w)).toEqual([])
      await off(w.id)
      // The restored database holds the values of its day; the ledger says zero.
      const observe = () => collectUsage(pool, { limit: 500, log: () => {}, runner: async ({ database }) => ({ database, observed_at: new Date().toISOString(), usage: { 'users.limit': 1, 'storage.limit_mb': 1, 'branches.extra_limit': 0 },
        limit_gates: { 'users.limit': [], 'storage.limit_mb': [], 'branches.extra_limit': [] }, features: { 'ai.balance.granted': 5, 'ai.allowance.trial': 0, 'ai.allowance.monthly': 0 } }) })
      await observe(); await observe()
      expect((await jobs(w)).map(job => job.payload.binding.registryRevision)).toEqual([3])
      await drain()
      expect(of(w)).toHaveLength(1)
    })

    it('a backup asked for by the team is refused and queued nowhere, and is accepted after --off', async () => {
      const w = await workspace()
      const backup = () => enqueueSharedJob(pool, w.id, vendor, { schemaVersion: 1, operation: 'backup', requestId: randomUUID() }, 'Back it up')
      await on(w.id)
      await expect(backup()).rejects.toThrow('tenant_unavailable')
      expect(await jobs(w)).toEqual([])
      await off(w.id)
      expect(await backup()).toMatchObject({ state: 'queued' })
      expect((await jobs(w)).map(job => job.payload.binding.registryRevision)).toEqual([3])
    })

    it('object storage: a workspace without a row is discovered after --off, a request meanwhile is refused, and nothing is claimed', async () => {
      const w = await workspace()
      await onboarded(w)
      const storage = async () => (await pool.query('SELECT operation,state FROM tenant_storage WHERE control_tenant_id=$1', [w.id])).rows
      const ran: string[] = []
      const runner = async (input: { tenant_id: string; operation: string; request_id: string }) => { ran.push(input.tenant_id); return { operation: input.operation, tenantId: input.tenant_id, requestId: input.request_id, state: 'active', stage: 'verified' } }
      await on(w.id)
      await discoverTenantStorage(pool)
      expect((await claimTenantStorage(pool, 100)).filter(claim => claim.tenantId === w.id)).toEqual([])
      await expect(requestTenantStorage(pool, w.id, 'ensure', vendor, 'Try it again')).rejects.toThrow('tenant_operations_unavailable')
      expect(await storage()).toEqual([])
      await off(w.id)
      await runTenantStorageDue(pool, runner, { signal: new AbortController().signal, limit: 100 })
      await runTenantStorageDue(pool, runner, { signal: new AbortController().signal, limit: 100 })
      expect(ran.filter(id => id === w.id)).toHaveLength(1)
      expect(await storage()).toEqual([{ operation: 'ensure', state: 'active' }])
    })
  })

  describe('what else goes on for a closed workspace', () => {
    const invitationOf = async (w: Workspace) => (await pool.query("SELECT o.status,o.attempts,o.payload ? 'token' AS token,i.delivery_status FROM commercial_outbox o JOIN admin_invitations i ON i.id::text=o.aggregate_id WHERE o.kind=$2 AND i.tenant_id=$1", [w.id, INVITATION_KIND])).rows[0]
    const billing = async (w: Paid) => (await pool.query('SELECT billing_blocked_at,renewal_failure FROM subscriptions WHERE id=$1', [w.subscription])).rows[0]
    /** The renewal falls due today, and the saved card pays it. */
    async function renewable(w: Paid) {
      const token = `tok_${hex()}`
      adapter.addToken(token)
      await seedPaymentMethod(pool, w.customer, token)
      await pool.query('UPDATE subscriptions SET renewal_at=$2,auto_renew_enabled=true,auto_renew_consent_at=now(),revision=revision+1 WHERE id=$1', [w.subscription, riyadhDate(new Date())])
    }

    it('B2: the address still stands for the mails, the renewal and the card, and not for a route that is off for another reason', async () => {
      const w = await subscribed(), box = mailbox()
      await renewable(w)
      await on(w.id)
      expect(await origins()(w.customer)).toBe(`https://${w.host}`)
      await invite(w)
      for (let pass = 0; pass < 2; pass++) await sendInvitationOutbox(pool, { mail: box.mail, returnOrigin: origins(), limit: 100 })
      expect(box.sent.filter(m => m.to === `${w.customer}@example.test`)).toHaveLength(1)
      expect(await invitationOf(w)).toMatchObject({ status: 'done', attempts: 0, delivery_status: 'sent' })
      expect(await generateRenewals(pool, { returnOrigin: origins(), subscription_id: w.subscription })).toHaveLength(1)
      expect(await chargeSavedCards(pool, { adapter, returnOrigin: origins(), subscription_id: w.subscription })).toEqual({ charged: 1, failed: 0 })
      expect(await billing(w)).toEqual({ billing_blocked_at: null, renewal_failure: null })

      const elsewhere = await subscribed()
      await pool.query(ROUTE_OFF, [elsewhere.id])
      await expect(origins()(elsewhere.customer)).rejects.toMatchObject({ code: 'return_url_forbidden' })
      await off(w.id)
      expect(await origins()(w.customer)).toBe(`https://${w.host}`)
    })

    it('B3: a status push selected just before --on runs nothing and counts no failure; --off has the status pushed again', async () => {
      const w = await workspace(), told: unknown[] = [], log = vi.fn()
      const push = (busy?: () => Promise<boolean>) => syncTenantStatus(pool, { limit: 500, log, busy, runner: async input => { if (input.tenant_id === w.id) told.push(input) } })
      const state = async () => (await pool.query('SELECT status,status_pushed,status_failures,status_next_at FROM entitlement_state WHERE control_tenant_id=$1', [w.id])).rows[0]
      await moveVendorSuspension(pool, { tenant_id: w.id, move: 'suspend', reason: 'Pause it', actor: 'cli:alice' })
      // The list of due pushes is read first; the workspace is closed before its turn comes.
      let closed = false
      expect(await push(async () => { if (!closed) { closed = true; await on(w.id) } return false })).toMatchObject({ failed: [] })
      expect(told).toEqual([])
      expect(await state()).toEqual({ status: 'suspended', status_pushed: 'active', status_failures: 0, status_next_at: null })
      await push()
      expect(told).toEqual([])
      await off(w.id)
      expect(await state()).toEqual({ status: 'suspended', status_pushed: null, status_failures: 0, status_next_at: null })
      await push(); await push()
      expect(told).toEqual([{ tenant_id: w.id, status: 'suspended', suspension_reason: 'vendor' }])
      expect(log).not.toHaveBeenCalled()
      // One that was confirmed before is confirmed again too: the database may be another one now.
      await on(w.id); await off(w.id); await push()
      expect(told).toHaveLength(2)
    })

    it('B4: an observation that was under way when it was closed is skipped without a failure in the log, and any other failure is logged', async () => {
      const w = await workspace(), broken = await workspace(), log = vi.fn()
      const result = await collectUsage(pool, { limit: 500, log, runner: async ({ tenant_id, database }) => {
        if (tenant_id === w.id) { await on(w.id); throw new Error('database_unavailable') }
        if (tenant_id === broken.id) throw new Error('script_failed')
        return { database }
      } })
      expect(result.recorded).toBe(0)
      expect(log.mock.calls.map(([message]) => message)).toEqual([`tenant ${broken.id}: script_failed`])
    })

    it('B4: no observation is started in a workspace closed after the run listed it', async () => {
      const w = await workspace(), observed: string[] = [], log = vi.fn()
      let closed = false
      await collectUsage(pool, { limit: 500, log, busy: async () => { if (!closed) { closed = true; await on(w.id) } return false },
        runner: async ({ tenant_id, database }) => { observed.push(tenant_id); return { database } } })
      expect(closed).toBe(true)
      expect(observed.length).toBeGreaterThan(0)
      expect(observed).not.toContain(w.id)
      expect(log).not.toHaveBeenCalled()
    })

    it('B5: «find my workspace» still mails the address of a closed workspace', async () => {
      const w = await subscribed(), gone = await subscribed(), box = mailbox()
      await on(w.id)
      await pool.query(ROUTE_OFF, [gone.id])
      for (const x of [w, gone]) await queueWorkspaceLookup(pool, { email: `${x.customer}@example.test`, client_address: '203.0.113.7' })
      await runWorkspaceLookups(pool, { key: LOOKUP_KEY, mail: box.mail, returnOrigin: origins() })
      expect(box.sent.map(m => m.to)).toEqual([`${w.customer}@example.test`])
      expect(box.sent[0]!.text).toContain(`https://${w.host}/login`)
      expect((await pool.query("SELECT status FROM commercial_outbox WHERE kind=$1 AND payload->'customer_ids' ? $2", [WORKSPACE_LOOKUP_NOTICE_KIND, w.customer])).rows).toEqual([{ status: 'done' }])
    })

    describe('B6: a trial deadline', () => {
      /** The subscription runs a trial again, so its deadline is what the workspace enforces. */
      async function trialing(): Promise<Paid & { order: string }> {
        const w = await subscribed()
        await pool.query("UPDATE subscriptions SET state='trialing',trial_ends_at=now()+interval '5 days',revision=revision+1 WHERE id=$1", [w.subscription])
        return { ...w, order: (await pool.query('SELECT id FROM orders WHERE subscription_id=$1', [w.subscription])).rows[0].id }
      }
      const push = (w: Paid & { order: string }) => transaction(pool, async client => {
        await client.query('SELECT 1 FROM subscriptions WHERE id=$1 FOR UPDATE', [w.subscription])
        await pushTrialEndOn(client, { id: w.order, subscription_id: w.subscription })
      })
      const failures = async (w: Paid) => (await pool.query("SELECT reason FROM audit_events WHERE action='trial.expiry_push_failed' AND subject=$1", [w.subscription])).rows
      const deadlines = async (w: Paid) => (await jobs(w)).filter(job => job.payload.origin === 'trial-end').map(job => job.payload.authority.trial_ends_at)
      const endOf = async (w: Paid) => (await pool.query('SELECT trial_ends_at FROM subscriptions WHERE id=$1', [w.subscription])).rows[0].trial_ends_at.toISOString()

      it('that could not be sent while it was closed is sent once after --off, as it stands then', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => {})
        const w = await trialing(), { drain, of } = worker()
        await on(w.id)
        await push(w)
        await pool.query("UPDATE subscriptions SET trial_ends_at=trial_ends_at+interval '3 days',revision=revision+1 WHERE id=$1", [w.subscription])
        await push(w)
        expect(await failures(w)).toEqual([1, 2].map(() => ({ reason: 'tenant_binding_unavailable' })))
        expect(await jobs(w)).toEqual([])
        expect(await off(w.id)).toBe('opened')
        expect(await deadlines(w)).toEqual([await endOf(w)])
        await drain()
        expect(of(w)).toHaveLength(1)
        await unchangedBy(async () => { expect(await off(w.id)).toBe('unchanged') })
      })

      it('of a trial paid for meanwhile is lifted, not restored', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => {})
        const w = await trialing()
        await on(w.id)
        await push(w)
        await pool.query("UPDATE subscriptions SET state='active',trial_outcome='converted',trial_ended_at=now(),revision=revision+1 WHERE id=$1", [w.subscription])
        await off(w.id)
        expect(await deadlines(w)).toEqual([null])
      })

      it('that was sent before, or failed before the maintenance, is not sent by --off', async () => {
        const w = await trialing()
        await push(w)
        expect(await deadlines(w)).toHaveLength(1)
        await pool.query("UPDATE shared_jobs SET state='verified' WHERE control_tenant_id=$1", [w.id])
        await on(w.id); await off(w.id)
        expect(await deadlines(w)).toHaveLength(1)
      })

      it('is not sent to a workspace the team feeds by now, though its subscription still runs a trial', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => {})
        const w = await trialing()
        await on(w.id)
        await push(w)
        await transaction(pool, client => switchSource(client, { tenantId: w.id, to: 'manual', actor: 'cli:alice', reason: 'By hand from now on' }))
        await off(w.id)
        expect(await jobs(w)).toEqual([])
        expect(await failures(w)).toHaveLength(1)
      })

      const OPEN = 'no open maintenance: tenant'
      it('is sent by a second --off when the first one died after its commit, and the command says so', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => {})
        const w = await trialing()
        await on(w.id)
        await push(w)
        await expect(off(w.id, {}, diesAfterCommit())).rejects.toThrow('killed')
        await publishFile()
        // Its route is off for another reason when the command is repeated: the deadline is still owed, and is sent once the route is back.
        await pool.query(ROUTE_OFF, [w.id])
        expect((await cli([w.id, '--off', ...cliWho])).stdout).toBe(`${OPEN} ${w.id}\nits trial deadline, kept back while it was closed, could still not be sent (see trial.expiry_push_failed in the audit log): run the same command again\n`)
        expect(await jobs(w)).toEqual([])
        await pool.query(ROUTE_ON, [w.id])
        expect((await cli([w.id, '--off', ...cliWho])).stdout).toBe(`${OPEN} ${w.id}\nits trial deadline, kept back while it was closed, was sent now\n`)
        expect(await deadlines(w)).toEqual([await endOf(w)])
        await unchangedBy(async () => { expect((await cli([w.id, '--off', ...cliWho])).stdout).toBe(`${OPEN} ${w.id}\n`) })
      })

      it('that a dead --off left unsent is sent by the --off of a later maintenance, however long after', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => {})
        const w = await trialing()
        await on(w.id)
        await push(w)
        await expect(off(w.id, {}, diesAfterCommit())).rejects.toThrow('killed')
        await publishFile()
        await pool.query("UPDATE workspace_maintenance SET opened_at=opened_at-interval '2 days',closed_at=closed_at-interval '2 days' WHERE control_tenant_id=$1", [w.id])
        await redateAuditEvents(pool, "created_at-interval '2 days'", "action='trial.expiry_push_failed' AND subject=$1", [w.subscription])
        await on(w.id)
        expect(await reopen(w.id)).toEqual({ result: 'opened', trialEnd: 'sent' })
        expect(await deadlines(w)).toEqual([await endOf(w)])
      })

      it('that failed after the workspace was open again, for another reason, is not the command\'s: a repeat of --off changes nothing, then or once the route is back', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => {})
        const w = await trialing()
        await on(w.id)
        expect(await reopen(w.id)).toEqual({ result: 'opened', trialEnd: null })
        await pool.query(ROUTE_OFF, [w.id])
        await push(w)
        expect(await failures(w)).toHaveLength(1)
        await unchangedBy(async () => { expect(await reopen(w.id)).toEqual({ result: 'unchanged', trialEnd: null }) })
        await pool.query(ROUTE_ON, [w.id])
        await unchangedBy(async () => { expect(await reopen(w.id)).toEqual({ result: 'unchanged', trialEnd: null }) })
      })

      it('that a later push already carried is not sent again', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => {})
        const w = await trialing()
        await on(w.id)
        await push(w)
        await expect(off(w.id, {}, diesAfterCommit())).rejects.toThrow('killed')
        await publishFile()
        await push(w)
        await unchangedBy(async () => { expect(await reopen(w.id)).toEqual({ result: 'unchanged', trialEnd: null }) })
        expect(await deadlines(w)).toHaveLength(1)
      })

      it('goes out with an order that is still being delivered, and is owed until that delivery ends', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => {})
        const w = await trialing(), { drain, of } = worker()
        await on(w.id)
        await push(w)
        // A renewal of the revision that runs: its delivery carries the deadline.
        const { order } = await renewalOf(w, 'queued')
        expect(await reopen(w.id)).toEqual({ result: 'opened', trialEnd: 'with_order' })
        await unchangedBy(async () => { expect(await reopen(w.id)).toEqual({ result: 'unchanged', trialEnd: 'with_order' }) })
        await processFulfillmentOutbox(pool, { limit: 100 }); await drain()
        expect(of(w).map(job => job.authority.order_id)).toContain(order)
        const before = (await jobs(w)).length
        await unchangedBy(async () => { expect(await reopen(w.id)).toEqual({ result: 'unchanged', trialEnd: null }) })
        expect(await jobs(w)).toHaveLength(before)
      })

      it('is sent past an order of the same revision that was cancelled before it was delivered, and stays owed to one cancelled later', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => {})
        const cancelled = await trialing(), later = await trialing()
        for (const w of [cancelled, later]) { await on(w.id); await push(w) }
        await cancel((await renewalOf(cancelled, 'not_started')).order)
        expect(await reopen(cancelled.id)).toEqual({ result: 'opened', trialEnd: 'sent' })
        expect(await deadlines(cancelled)).toEqual([await endOf(cancelled)])
        const { order } = await renewalOf(later, 'not_started')
        // The operator is told what to do about a later cancellation, which nothing else sends the deadline for.
        expect(await command([later.id, '--off', ...cliWho])).toMatchObject({ code: 0, stderr: '', stdout: `tenant ${later.id} is open again (reopened)\nits trial deadline, kept back while it was closed, goes out with the order being delivered; if that order is cancelled, run --off again to send it, unless the workspace is closed for another maintenance by then: the --off that ends that one sends it\n` })
        await cancel(order)
        expect(await reopen(later.id)).toEqual({ result: 'unchanged', trialEnd: 'sent' })
        expect(await deadlines(later)).toEqual([await endOf(later)])
      })
      const cancel = (order: string) => pool.query('UPDATE orders SET cancelled=true WHERE id=$1', [order])
      /** The latest order of the subscription renews the revision it runs. */
      async function renewalOf(w: Paid, state: 'queued' | 'not_started') {
        const order = randomUUID()
        await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,expected_applied_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent)
          VALUES($1,$2,$3,'renewal',$4,$5,$5,$6,$7,$8,'test',100,'SAR',2)`, [order, w.customer, w.subscription, randomUUID(), w.applied, state === 'queued' ? 'paid' : 'awaiting_payment', state, randomUUID()])
        if (state === 'queued') await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload) VALUES($1,'fulfillment.enqueue',$2,$3,$4)", [randomUUID(), order, randomUUID(), { order_id: order }])
        return { order }
      }

      it('that another operator\'s --on overtakes between the end of a maintenance and its sending waits for that maintenance, and the command says to leave it closed', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => {})
        const w = await trialing(), said: string[] = []
        await on(w.id)
        await push(w)
        // The command's first connection publishes the route, its second sends the deadline: the other operator closes the workspace in between.
        let connections = 0
        const overtaken = { query: pool.query.bind(pool), connect: async () => { if (++connections === 2) await on(w.id, { operator: 'cli:bob', reason: 'Second attempt' }); return pool.connect() } } as unknown as Pool
        await workspaceMaintenance({ pool: overtaken, config: { tenantRegistryPath: registry } as Config, out: line => said.push(line) }, [w.id, '--off', ...cliWho])
        expect(said).toEqual([`tenant ${w.id} is open again (reopened)`, 'its trial deadline, kept back while it was closed, was not sent: the workspace is closed for another maintenance by now, and the --off that ends it sends the deadline'])
        expect(await rows(w)).toMatchObject([{ open: false }, { operator: 'cli:bob', open: true }])
        expect(await reopen(w.id)).toEqual({ result: 'opened', trialEnd: 'sent' })
        expect(await deadlines(w)).toEqual([await endOf(w)])
      })

      it('is not queued for a route that was closed while the push was being written', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => {})
        const w = await trialing(), writing = await pool.connect()
        try {
          await writing.query('BEGIN')
          await writing.query('SELECT 1 FROM subscriptions WHERE id=$1 FOR UPDATE', [w.subscription])
          // The push reads the enabled route, then waits for the tenant's state row until `--on` has committed.
          const query = writing.query
          let closed = false
          writing.query = (async (...args: unknown[]) => {
            if (!closed && typeof args[0] === 'string' && args[0].startsWith('UPDATE subscriptions SET revision')) { closed = true; expect(await on(w.id)).toMatchObject({ result: 'closed' }) }
            return Reflect.apply(query, writing, args)
          }) as PoolClient['query']
          await pushTrialEndOn(writing, { id: w.order, subscription_id: w.subscription })
          writing.query = query
          await writing.query('COMMIT')
          expect(closed).toBe(true)
        } finally { writing.release() }
        expect(await jobs(w)).toEqual([])
        expect(await failures(w)).toEqual([{ reason: 'tenant_binding_unavailable' }])
        await off(w.id)
        expect(await deadlines(w)).toEqual([await endOf(w)])
      })
    })

    it('a whole scheduler tick, the evaluation, the storage pass and a usage run log no failure and stop nothing, and another workspace is served throughout', async () => {
      const w = await subscribed(), other = await subscribed(), box = mailbox(), { drain, of } = worker()
      const logged: unknown[] = [], told: string[] = [], observed: string[] = [], stored: string[] = []
      for (const x of [w, other]) {
        await renewable(x)
        await invite(x)
        await pool.query("UPDATE entitlement_state SET status_pushed=NULL WHERE control_tenant_id=$1", [x.id])
      }
      await on(w.id)
      const waiting = await paidOrder(w), served = await paidOrder(other)
      // Everything else in this database is confirmed, so the few pushes of a tick are for these two.
      await pool.query('UPDATE entitlement_state SET status_pushed=status,suspension_reason_pushed=suspension_reason WHERE control_tenant_id<>ALL($1::uuid[])', [[w.id, other.id]])
      await pool.query('INSERT INTO tenant_storage(control_tenant_id) VALUES($1),($2)', [w.id, other.id])
      const log = (message: string, error?: unknown) => { logged.push([message, error instanceof Error ? error.message : error]) }
      const scheduler = createCommercialScheduler({ pool, config: { key: LOOKUP_KEY } as Config, log, paymentAdapter: adapter, mailAdapter: box.mail,
        env: { LIWAN_TENANCY_MODE: 'shared', LIWAN_PAYMENT_RETURN_ORIGINS: 'https://*.maint.test', LIWAN_VENDOR_ALERT_EMAIL_TO: 'owner@example.test', LIWAN_COMMERCIAL_RECONCILE_EVERY: '1' },
        tenantStatusRunner: async input => { told.push(input.tenant_id) },
        usageRunner: async ({ tenant_id, database }) => { observed.push(tenant_id); return { database, observed_at: new Date().toISOString(), usage: { 'users.limit': 1, 'storage.limit_mb': 1, 'branches.extra_limit': 0 }, limit_gates: { 'users.limit': [], 'storage.limit_mb': [], 'branches.extra_limit': [] } } } })
      for (let tick = 0; tick < 2; tick++) { await scheduler.tick(); await scheduler.usageIdle() }
      await runEvaluatePass(pool, { ctx: { mapping: MAPPING, now: () => new Date() }, log })
      await runTenantStorageDue(pool, async input => { stored.push(input.tenant_id); return { operation: input.operation, tenantId: input.tenant_id, requestId: input.request_id, state: 'active', stage: 'verified' } }, { signal: new AbortController().signal, limit: 100 })
      await drain()

      expect(logged).toEqual([])
      expect((await pool.query("SELECT 1 FROM shared_jobs WHERE state='needs_intervention'")).rowCount).toBe(0)
      expect(await billing(w)).toEqual({ billing_blocked_at: null, renewal_failure: null })
      expect(await invitationOf(w)).toMatchObject({ status: 'done', attempts: 0, delivery_status: 'sent' })
      expect(await outboxOf(waiting.order)).toEqual({ status: 'pending', attempts: 0 })
      expect(await jobs(w)).toEqual([])
      expect([told, observed, stored].map(list => list.includes(w.id))).toEqual([false, false, false])
      // The other workspace: its status, its observation, its storage run and its paid order all went through.
      expect([told, observed, stored].map(list => list.includes(other.id))).toEqual([true, true, true])
      expect(of(other).map(job => job.authority.order_id)).toEqual([served.order])
      expect(await publishedTarget(other)).toMatchObject({ enabled: true, registryRevision: 1 })
    })
    const outboxOf = async (order: string) => (await pool.query("SELECT status,attempts FROM commercial_outbox WHERE aggregate_id=$1 AND kind='fulfillment.enqueue'", [order])).rows[0]
  })

  describe('who else may touch it', () => {
    it('nobody publishes its route: a registry change, a move and an export are refused by name', async () => {
      const w = await workspace()
      await on(w.id)
      const target = { host: w.host, tenantId: w.slug, database: w.database, filestore: w.database, registryRevision: 3, retired: false }
      const { snapshotRevision } = await published()
      await unchangedBy(async () => {
        for (const enabled of [true, false]) await expect(publishRegistryMutation(pool, registry, vendor, { controlTenantId: w.id, expectedSnapshotRevision: snapshotRevision, reason: 'Change its route', target: { ...target, enabled } })).rejects.toMatchObject({ code: 'workspace_maintenance_open' })
        await expect(exportTenant(pool, w.id)).rejects.toMatchObject({ code: 'workspace_maintenance_open' })
        for (const to of ['dedicated', 'shared'] as const) await expect(changeHosting(pool, registry, { ...who, tenantId: w.id, to })).rejects.toMatchObject({ code: 'workspace_maintenance_open' })
      })
      await off(w.id)
      await publishRegistryMutation(pool, registry, vendor, { controlTenantId: w.id, expectedSnapshotRevision: (await published()).snapshotRevision, reason: 'Change its route', target: { ...target, enabled: false, registryRevision: 4 } })
      expect(await binding(w)).toMatchObject({ enabled: false, revision: 4 })
    })

    it('the team is refused by name, with nothing written, what would act on the workspace or its manager', async () => {
      const w = await subscribed()
      await onboarded(w)
      // A subscription suspended while an invoice is overdue and a trial end was never settled: resuming it sends the workspace a new expiry.
      const trialEnd = () => pool.query("UPDATE subscriptions SET trial_ends_at=now()-interval '1 day',trial_outcome=NULL,revision=revision+1 WHERE id=$1", [w.subscription])
      await invite(w)
      await pool.query('UPDATE admin_invitations SET consumed_at=now() WHERE tenant_id=$1', [w.id])
      await on(w.id)
      const audit = { actor: 'cli:alice', reason: 'Asked by the customer', metadata: {} }, refused = { code: 'tenant_binding_unavailable' }
      await unchangedBy(async () => {
        await expect(changeAdminLogin(pool, { customer_id: w.customer, admin_login: 'new@example.test', reason: 'Asked by the customer', actor: 'cli:alice', client_address: null })).rejects.toMatchObject(refused)
        await expect(resendInvitation(pool, { customer_id: w.customer, ttl_seconds: 3600, audit })).rejects.toMatchObject(refused)
        await expect(requestDeletion(pool, { actor: 'customer', client_address: null, customer_id: w.customer, secret: 'x'.repeat(32) })).rejects.toMatchObject(refused)
        const runtime = { projectName: 'liwan-shared-maintenance' } as SharedRuntimeConfig
        await expect(approveOdooRestore(pool, runtime, vendor, w.id, { backup_id: randomUUID(), reason: 'Look at yesterday' })).rejects.toThrow('tenant_unavailable')
        await expect(requestRestorePublication(pool, runtime, vendor, w.id, randomUUID(), 'Look at yesterday')).rejects.toMatchObject(refused)
        await expect(grantPermanentEntitlement(pool, { tenantId: w.id, apps: 'all', replaces: 'billing', actor: 'cli:alice', reason: 'By hand', dryRun: false })).rejects.toThrow('no enabled workspace binding')
      })
      // A suspension and an ordinary resume are only recorded, and go on.
      const move = (way: 'suspend' | 'resume') => moveVendorSuspension(pool, { tenant_id: w.id, move: way, reason: 'Pause it', actor: 'cli:alice' })
      expect(await move('suspend')).toMatchObject({ result: 'changed' }); expect(await move('resume')).toMatchObject({ result: 'changed' })
      await trialEnd()
      await pool.query(`INSERT INTO invoices(id,customer_id,subscription_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,due_at)
        VALUES($1,$2,$3,'renewal','issued','SAR',2,100,15,115,'2026-01-01','2026-02-01',now()-interval '2 days')`, [randomUUID(), w.customer, w.subscription])
      expect(await move('suspend')).toMatchObject({ result: 'changed' })
      await unchangedBy(() => expect(move('resume')).rejects.toMatchObject(refused))
      const trial = await subscribed()
      await pool.query("UPDATE subscriptions SET state='trialing',trial_ends_at=now()+interval '5 days',revision=revision+1 WHERE id=$1", [trial.subscription])
      await on(trial.id)
      const extend = () => unchangedBy(() => expect(extendTrial(pool, { subscription_id: trial.subscription, days: 3, reason: 'Goodwill', actor: 'cli:alice' })).rejects.toMatchObject(refused))
      await extend()
      // Past its end the same request reopens the trial, and is refused alike.
      await pool.query("UPDATE subscriptions SET trial_ends_at=now()-interval '1 hour',revision=revision+1 WHERE id=$1", [trial.subscription])
      await pool.query('UPDATE tenants SET post_trial_supported=true,excess_supported=true WHERE id=$1', [trial.id])
      await extend()
    })

    it('its manager is still reachable for a first order that names none, and one of a route off for another reason is not', async () => {
      const w = await workspace(), nobody = { enrollment_request_id: null, admin_login: null, tenant_id: w.id }
      await on(w.id)
      expect(await hasReachableManager(pool, nobody, undefined, 'shared')).toBe(true)
      await off(w.id)
      await pool.query(ROUTE_OFF, [w.id])
      expect(await hasReachableManager(pool, nobody, undefined, 'shared')).toBe(false)
    })

    it('a deletion that fell due waits for it', async () => {
      const w = await workspace()
      await on(w.id)
      await insertDeletion(w, 'due')
      const checks = async () => (await deletionPrechecks(pool as never, (await pool.query('SELECT * FROM tenant_deletion_requests WHERE customer_id=$1', [w.customer])).rows[0], w.id)).checks.find(check => check.code === 'no_workspace_maintenance')
      expect(await checks()).toEqual({ code: 'no_workspace_maintenance', ok: false })
      await off(w.id)
      expect(await checks()).toEqual({ code: 'no_workspace_maintenance', ok: true })
    })
  })

  it('the table holds one open maintenance of a workspace, a real reason, and an outcome exactly when it is over', async () => {
    const w = await workspace()
    const insert = (columns: string, values: string) => pool.query(`INSERT INTO workspace_maintenance(control_tenant_id,operator,${columns}) VALUES($1,'cli:alice',${values})`, [w.id])
    for (const [columns, values] of [['reason', "'  ab  '"], ['reason', "repeat('x',1001)"], ['reason,outcome', "'Restore it','restored'"], ['reason,closed_at', "'Restore it',now()"],
      ['reason,closed_at,outcome', "'Restore it',now(),'lost'"], ['reason,closed_at,outcome', "'Restore it',now()-interval '1 hour','restored'"]] as const) await expect(insert(columns, values), values).rejects.toMatchObject({ code: '23514' })
    await insert('reason,closed_at,outcome', "'Restore it',now(),'restored'")
    await insert('reason', "'Restore it'")
    await expect(insert('reason', "'Restore it'")).rejects.toMatchObject({ code: '23505' })
    await pool.query('DELETE FROM workspace_maintenance WHERE control_tenant_id=$1', [w.id])
  })

  it('tells the owner after an hour and again each further day, with the paid orders that wait, and stops after --off', async () => {
    const w = await subscribed(), orphan = await workspace(), box = mailbox()
    await pool.query('UPDATE customers SET tenant_id=NULL WHERE id=$1', [orphan.customer])
    await on(w.id); await on(orphan.id)
    await paidOrder(w)
    const opened = (await pool.query('SELECT opened_at FROM workspace_maintenance WHERE control_tenant_id=$1 AND closed_at IS NULL', [w.id])).rows[0].opened_at as Date
    const scan = (hours: number) => sendVendorAlerts(pool, { now: new Date(opened.getTime() + hours * HOUR_MS), env: { LIWAN_VENDOR_ALERT_EMAIL_TO: 'owner@example.test' }, mail: box.mail, log: () => {} })
    const alerts = async (customer: string | null) => (await pool.query("SELECT payload FROM commercial_outbox WHERE kind=$1 AND payload->>'event'='workspace_maintenance_open' AND payload->>'customer_id' IS NOT DISTINCT FROM $2 ORDER BY created_at", [VENDOR_ALERT_KIND, customer])).rows.map(row => row.payload)
    await scan(0.9)
    expect(await alerts(w.customer)).toEqual([])
    await scan(1.1); await scan(2); await scan(23)
    expect(await alerts(w.customer)).toHaveLength(1)
    expect((await alerts(w.customer))[0].lines).toEqual(expect.arrayContaining([expect.stringContaining(who.reason), expect.stringContaining('cli:alice'), 'طلبات مدفوعة تنتظر التسليم: 1']))
    await scan(25)
    expect(await alerts(w.customer)).toHaveLength(2)
    // Past the 72 hours after which a fact is too old for the other alerts, it is still told.
    await scan(80.1); await scan(81)
    expect(await alerts(w.customer)).toHaveLength(3)
    expect((await alerts(w.customer))[2].lines).toContain('مغلقة منذ 80 ساعة.')
    expect((await alerts(null)).length).toBeGreaterThan(0)
    expect(box.sent.filter(m => m.subject.includes('مغلقة للصيانة')).length).toBeGreaterThanOrEqual(3)
    await off(w.id); await off(orphan.id)
    await scan(200)
    expect(await alerts(w.customer)).toHaveLength(3)
  })
})
