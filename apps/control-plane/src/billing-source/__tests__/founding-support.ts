import { randomUUID } from 'node:crypto'
import { mkdtemp, realpath, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Pool, type PoolClient } from 'pg'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { createRelease } from '../../commercial/catalog-releases.js'
import type { Config } from '../../config.js'
import { transaction } from '../../db.js'
import type { SubscriptionSnapshot } from '../../events/catalogue.js'
import { dispatchSharedOnce } from '../../shared/job-dispatcher.js'
import type { SharedFencedAdapter } from '../../shared/job-worker.js'
import { reconcileOdooOnboardings } from '../../shared/odoo-adapter.js'
import { businessKey, payloadDigest } from '../../shared/provisioning.js'
import { evaluateSubscription } from '../evaluate.js'
import { foundingExecutionRequestSchema, sameExecutionBinding, sameExecutionGrant, type FoundingExecutionBinding, type FoundingExecutionGrant, type FoundingExecutionState } from '../founding-execution-wire.js'
import { runFoundingPass } from '../founding.js'
import type { FoundingContext } from '../founding-state.js'
import { applySnapshot } from '../snapshot-store.js'
import { stubClient } from './source-support.js'
import { MAPPING, NO_PRODUCTS, snapshotOf } from './support.js'

export const TEAM = { name: 'Liwan support', login: 'team@liwan.test' }
let counter = 0
/** An id no other row of the database uses: a subscription's, a Liwan customer's or an invoice's. */
export const nextId = () => Date.now() * 100 + ++counter

/** A process that stops before its statement number `statements`: from then on nothing it sends reaches the database, no rollback either. */
export function stoppingPool(pool: Pool, statements: number) {
  let left = statements
  const state = { stopped: false, statement: '' }
  const alive = (sql: unknown) => { if (state.stopped || left-- === 0) { if (!state.stopped) state.statement = typeof sql === 'string' ? sql : 'query'; state.stopped = true; throw Error('process_stopped') } }
  const on = { query: async (...args: Parameters<Pool['query']>) => { alive(args[0]); return pool.query(...args) }, connect: async () => {
    alive('CONNECT')
    const client = await pool.connect()
    return { query: async (...args: Parameters<PoolClient['query']>) => { alive(args[0]); return client.query(...args) }, release: (broken?: boolean) => client.release(state.stopped || broken) }
  } }
  return { on: on as unknown as Pool, state }
}

/** A database of its own (the founding pass reads every row there is) whose first pull has succeeded, the worker's configuration with founding on, and an effect that builds in memory. */
export async function foundingHarness(name: string) {
  const database = `liwan_control_scratch_${name}${randomUUID().slice(0, 8)}`
  const at = (path: string) => { const target = new URL(url!); target.pathname = `/${path}`; return target.toString() }
  const asAdmin = async (sql: string) => { const admin = new Pool({ connectionString: at('postgres') }); try { await admin.query(sql) } finally { await admin.end() } }
  await asAdmin(`CREATE DATABASE ${database}`)
  const pool = new Pool({ connectionString: at(database), max: 12 })
  const { version } = await setup(pool)
  await createRelease(pool, { issuer: 'founding-test', actorUid: 7 }, { catalog_version: version, reason: 'founding tests' }, NO_PRODUCTS)
  await pool.query("UPDATE billing_source_pull_state SET last_success_started_at=now() WHERE feed='subscriptions'")
  const root = await realpath(await mkdtemp(join(tmpdir(), 'liwan-founding-')))
  const runtime = { schemaVersion: 1, projectName: 'liwan-saas-founding', composeFile: join(root, 'compose.yml'), envFile: join(root, 'runtime.env'), stateDir: root, domainSuffix: 'founding.test' }
  await writeFile(runtime.composeFile, 'services: {}\n')
  await writeFile(runtime.envFile, '')
  await writeFile(join(root, 'runtime.json'), JSON.stringify(runtime))
  const config = { installationId: `founding-${randomUUID()}`, repositoryRoot: fileURLToPath(new URL('../../../../..', import.meta.url)), python: 'python3', founding: { supportAccount: TEAM },
    sharedRuntimeConfigPath: join(root, 'runtime.json'), tenantRegistryPath: join(root, 'registry.json') } as Config

  const ctx: FoundingContext = { mapping: MAPPING, now: () => new Date(), supportAccount: TEAM }
  /** What the API knows: no team account. */
  const apiCtx: FoundingContext = { mapping: MAPPING, now: () => new Date() }
  const logged: string[] = []
  const source = stubClient()
  // A synthetic source, independent of the real local execution records: a job keeps its original identity and generation.
  const executions = new Map<string, { binding: FoundingExecutionBinding; grant: FoundingExecutionGrant; state: FoundingExecutionState }>()
  source.foundingExecution.mockImplementation(async raw => {
    const request = foundingExecutionRequestSchema.parse(raw)
    let execution = executions.get(request.binding.job_id)
    if (!execution) {
      if (request.action !== 'issue') return { ok: false, reason: 'refused' }
      execution = { binding: structuredClone(request.binding), grant: { execution_id: randomUUID(), generation: 1, deadline_at: null }, state: 'issued' }
      executions.set(request.binding.job_id, execution)
    }
    if (!sameExecutionBinding(request.binding, execution.binding) || ('grant' in request && !sameExecutionGrant(request.grant, execution.grant))) return { ok: false, reason: 'conflict' }
    const allowed: Record<typeof request.action, FoundingExecutionState[]> = {
      issue: ['issued', 'consumed', 'publishing', 'delivered', 'confirmed', 'closing', 'closed'], status: ['issued', 'consumed', 'publishing', 'delivered', 'confirmed', 'closing', 'closed'],
      consume: ['issued', 'consumed'], publish: ['consumed', 'publishing'], deliver: ['publishing', 'delivered'], confirm: ['delivered', 'confirmed'],
      abort: ['issued', 'consumed', 'publishing', 'delivered', 'closing', 'closed'], close: ['closing', 'closed'],
    }
    if (!allowed[request.action].includes(execution.state)) return { ok: false, reason: 'terminal' }
    const transitions: Partial<Record<typeof request.action, FoundingExecutionState>> = { consume: 'consumed', publish: 'publishing', deliver: 'delivered', confirm: 'confirmed', abort: execution.state === 'closed' ? 'closed' : 'closing', close: 'closed' }
    execution.state = transitions[request.action] ?? execution.state
    return { ok: true, ...execution }
  })
  const built = new Set<string>()
  const adapter: SharedFencedAdapter = {
    foundingExecution: request => source.foundingExecution(request),
    observe: async job => built.has(job.binding.database)
      ? { state: 'present', binding: job.binding, businessKey: businessKey(job), payloadDigest: payloadDigest(job), verified: true, foundingSkipped: ['taxNumber'] } : { state: 'absent' },
    applyFenced: async ({ job }) => { built.add(job.binding.database) },
  }

  const one = async (sql: string, args: unknown[]) => (await pool.query(sql, args)).rows[0]
  const harness = {
    pool, config, ctx, apiCtx, logged, source,
    /** Founding on or off, as the worker's pass records it. */
    switchOn: (on: boolean) => pool.query(`UPDATE control_plane_state SET founding_enabled_since=${on ? 'now()' : 'NULL'}`),
    /** A snapshot of a customer of its own, in Saudi Arabia and without a logo. */
    snapshot(over: Partial<SubscriptionSnapshot> = {}): SubscriptionSnapshot {
      const id = over.id ?? nextId()
      const base = snapshotOf({})
      return snapshotOf({ id, revision: 1, status: 'active', customer: { id: nextId(), external_ref: `CUST-${id}` }, admin: { name: 'First admin', login: `admin${id}@example.test` },
        lines: [{ product_code: 'APP-CRM', quantity: 1, free_until: null }], company_profile: { ...base.company_profile, logo_url: null }, ...over })
    },
    apply: (snapshot: SubscriptionSnapshot, origin: 'event' | 'pull' = 'pull', as = ctx) => transaction(pool, client => applySnapshot(client, snapshot, origin, as)),
    evaluate: (id: number | string, as = ctx) => transaction(pool, client => evaluateSubscription(client, String(id), as)),
    /** A stored, pulled subscription. */
    async stored(over: Partial<SubscriptionSnapshot> = {}): Promise<SubscriptionSnapshot> {
      const snapshot = harness.snapshot(over)
      await harness.apply(snapshot)
      return snapshot
    },
    pass: (over: Partial<Parameters<typeof runFoundingPass>[1]> = {}, on: Pool = pool) => runFoundingPass(on, { client: source, config, log: message => { logged.push(message) }, ...over }),
    row: (id: number) => one('SELECT * FROM billing_source_subscriptions WHERE subscription_id=$1', [id]),
    onboarding: (tenantId: string) => one('SELECT * FROM shared_onboardings WHERE control_tenant_id=$1', [tenantId]),
    writeback: async (id: number) => (await one("SELECT body FROM billing_source_writebacks WHERE subscription_id=$1 AND kind='delivery'", [id]))?.body,
    /** The open issues of one subscription, by kind. */
    issues: async (id: number): Promise<Record<string, unknown>> => Object.fromEntries((await pool.query('SELECT kind,detail FROM billing_source_issues WHERE subject=$1 AND resolved_at IS NULL', [`subscription:${id}`])).rows.map(issue => [issue.kind, issue.detail])),
    /** Everything a founding creates, counted by the administrator's login, so a second copy under any other id is seen. */
    copies: (login: string) => one(`SELECT (SELECT count(*)::int FROM customers WHERE admin_login=$1) AS customers,(SELECT count(*)::int FROM shared_onboardings WHERE admin_login=$1) AS onboardings,
      (SELECT count(*)::int FROM tenants t JOIN shared_onboardings o ON o.control_tenant_id=t.id WHERE o.admin_login=$1) AS tenants,
      (SELECT count(*)::int FROM entitlement_state e JOIN shared_onboardings o ON o.control_tenant_id=e.control_tenant_id WHERE o.admin_login=$1) AS states,
      (SELECT count(*)::int FROM billing_source_subscriptions s JOIN shared_onboardings o ON o.control_tenant_id=s.control_tenant_id WHERE o.admin_login=$1) AS bindings,
      (SELECT count(*)::int FROM shared_registry_bindings b JOIN shared_onboardings o ON o.control_tenant_id=b.control_tenant_id WHERE o.admin_login=$1) AS routes,
      (SELECT count(*)::int FROM shared_jobs j JOIN shared_onboardings o ON o.control_tenant_id=j.control_tenant_id WHERE o.admin_login=$1 AND j.payload->>'operation'='provision') AS jobs`, [login]),
    /** How many rows a reservation could have written there are in all. */
    totals: () => one(`SELECT (SELECT count(*)::int FROM customers) AS customers,(SELECT count(*)::int FROM tenants) AS tenants,(SELECT count(*)::int FROM workspace_slugs) AS slugs,
      (SELECT count(*)::int FROM shared_onboardings) AS onboardings,(SELECT count(*)::int FROM entitlement_state) AS states,(SELECT count(*)::int FROM audit_events) AS audits`, []),
    /** Worker ticks until the workspace's provision job has run. */
    async build(tenantId: string): Promise<void> {
      const state = async () => (await one("SELECT state FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='provision'", [tenantId])).state
      while (await state() === 'queued') if ((await dispatchSharedOnce(pool, adapter)).state === 'idle') throw Error('the dispatcher does not pick the job')
    },
    activate: (on: Pool = pool) => reconcileOdooOnboardings(on, config, adapter, (message, error) => { throw Error(message, { cause: error }) }),
    /** Ends every founding under way without building it, so the next test starts with none. */
    async settle(): Promise<void> {
      await pool.query("UPDATE shared_jobs SET state='verified',lease_until=NULL WHERE state IN ('queued','running','needs_intervention')")
      await pool.query("UPDATE shared_onboardings SET stage='active',founding=NULL WHERE founding_sha256 IS NOT NULL AND stage<>'active'")
      await pool.query("UPDATE billing_source_subscriptions SET founding_mode='by_hand' WHERE control_tenant_id IS NULL")
    },
    async close(): Promise<void> {
      await pool.end()
      await asAdmin(`DROP DATABASE ${database} WITH (FORCE)`)
      await rm(root, { recursive: true, force: true })
    },
  }
  return harness
}
export type FoundingHarness = Awaited<ReturnType<typeof foundingHarness>>
