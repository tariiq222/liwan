// Real PostgreSQL: `operation-retry --clean-up` for a provision that failed half-way. The host effect is a stand-in that keeps what an
// attempt left and what it completed; its own rules are tested in tools/shared_saas_lifecycle/test_provision_cleanup_effect.py.
import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { Pool, type PoolClient } from 'pg'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { operationRetry } from '../admin-cli/operation-retry.js'
import { foundingRetryFixture } from '../billing-source/__tests__/founding-retry-support.js'
import { NO_PRODUCTS } from '../billing-source/__tests__/support.js'
import { processFoundingClosures } from '../billing-source/founding-closure.js'
import { readFoundingExecution } from '../billing-source/founding-execution.js'
import { createRelease } from '../commercial/catalog-releases.js'
import { processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { cancelOrder } from '../commercial/orders.js'
import { processJobRecoveries, requestProvisionCleanUp, requestSharedJobRecovery, retireCleanedRoutes } from '../shared/job-recovery.js'
import { dispatchSharedOnce } from '../shared/job-dispatcher.js'
import { expireSharedLeases, runSharedJob, type SharedFencedAdapter } from '../shared/job-worker.js'
import { businessKey, payloadDigest } from '../shared/provisioning.js'
import { hostOperatorActor, publishRegistryMutation, retireCleanedRoute } from '../shared/registry-store.js'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { setup, url } from './commercial-helpers.js'
import { stuckProvisionJob } from './helpers/stuck-shared-job.js'

type CleanUpInput = Parameters<NonNullable<SharedFencedAdapter['cleanUpProvision']>>[0]
/** One project host: what a failed attempt left, whether a workspace was completed, and every call in order. */
function fakeHost(source: Partial<SharedFencedAdapter> = {}) {
  const host = {
    left: false, complete: false, fails: true, calls: [] as string[], cleaned: [] as CleanUpInput[],
    /** Replaced by a test that changes something at that point. */
    beforePermit: async () => {}, afterCleanUp: () => {},
  }
  const adapter: SharedFencedAdapter = {
    ...source,
    async observe(job) {
      host.calls.push('observe')
      if (host.complete) return { state: 'present', binding: job.binding, businessKey: businessKey(job), payloadDigest: payloadDigest(job), verified: true }
      return { state: host.left ? 'unknown' : 'absent' }
    },
    async applyFenced() {
      host.calls.push('apply')
      host.left = true
      if (host.fails) throw new Error('shared_effect_unverified')
      host.left = false; host.complete = true
    },
    async cleanUpProvision(input) {
      host.calls.push('clean-up')
      await host.beforePermit()
      await input.assertOwned()
      host.cleaned.push(input)
      host.left = false
      host.afterCleanUp()
    },
  }
  return Object.assign(host, { adapter })
}
type Host = ReturnType<typeof fakeHost>

const suite = url ? describe : describe.skip
suite('the clean-up of a failed provision (requires CONTROL_TEST_DATABASE_URL)', () => {
  let pool: Pool, fixture: Awaited<ReturnType<typeof foundingRetryFixture>>, database: string, release: string
  const actor = hostOperatorActor(), reason = 'Operator checked the failed setup on the host'
  const jobRow = async (id: string) => (await pool.query('SELECT * FROM shared_jobs WHERE id=$1', [id])).rows[0]
  const onboarding = async (id: string) => (await pool.query('SELECT * FROM shared_onboardings WHERE job_id=$1', [id])).rows[0]
  const outcome = async (id: string) => (await pool.query('SELECT state,error FROM shared_job_recoveries WHERE job_id=$1', [id])).rows[0]
  const audits = async (id: string) => (await pool.query("SELECT actor,action,reason,metadata FROM audit_events WHERE subject=$1 AND action LIKE 'shared_job.recovery_%' ORDER BY created_at", [id])).rows
  const ask = (f: { jobId: string }, dryRun = false) =>
    requestProvisionCleanUp(pool, { jobId: f.jobId, actor, reason, auditActor: 'cli:alice', dryRun })
  const work = (host: Host) => processJobRecoveries(pool, host.adapter)
  /** Writes what the schema's own triggers refuse, to stand for a state another release or a race could leave. */
  const force = async (sql: string, values: unknown[]) => {
    const client = await pool.connect()
    try { await client.query('SET session_replication_role=replica'); await client.query(sql, values) }
    finally { await client.query('SET session_replication_role=DEFAULT'); client.release() }
  }

  beforeAll(async () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
    database = `liwan_control_scratch_cleanup${randomUUID().replaceAll('-', '').slice(0, 8)}`
    const adminUrl = new URL(url!); adminUrl.pathname = '/postgres'
    const admin = new Pool({ connectionString: adminUrl.toString() })
    try { await admin.query(`CREATE DATABASE ${database}`) } finally { await admin.end() }
    const dsn = new URL(url!); dsn.pathname = `/${database}`
    pool = new Pool({ connectionString: dsn.toString(), max: 8 })
    const { version } = await setup(pool)
    release = (await createRelease(pool, { issuer: 'provision-cleanup', actorUid: 7 }, { catalog_version: version, reason: 'Clean-up fixture release' }, NO_PRODUCTS)).release.id
    fixture = await foundingRetryFixture(pool)
  })
  // A job an earlier case left cleaned and refused must not reach the next case's pass.
  beforeEach(async () => { await pool.query("UPDATE shared_job_recoveries SET state='failed',error='fixture' WHERE state='cleaned'") })
  afterAll(async () => {
    vi.unstubAllEnvs()
    await fixture?.close(); await pool?.end()
    if (!database) return
    const adminUrl = new URL(url!); adminUrl.pathname = '/postgres'
    const admin = new Pool({ connectionString: adminUrl.toString() })
    try { await admin.query(`DROP DATABASE ${database} WITH (FORCE)`) } finally { await admin.end() }
  })

  /** A provision no subscription founded, whose effect failed half-way. */
  async function failedOrdinary() {
    await pool.query("UPDATE shared_job_recoveries SET state='failed',error='fixture',completed_at=now() WHERE state='pending'")
    const f = await fixture.createOrdinary(), host = fakeHost()
    await expect(runSharedJob(pool, f.jobId, host.adapter)).rejects.toThrow('shared_effect_unverified')
    expect(await jobRow(f.jobId)).toMatchObject({ state: 'needs_intervention', journal: { stage: 'needs_intervention' } })
    host.calls = []
    return { ...f, host }
  }
  /** The first order of a new customer who pays here, and the setup it asked for. */
  async function orderedSetup(login = `${randomUUID()}@example.test`) {
    const customer = randomUUID(), subscription = randomUUID(), target = randomUUID(), order = randomUUID()
    await pool.query("INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,'New customer','First admin',$2)", [customer, login])
    await pool.query('INSERT INTO subscriptions(id,customer_id) VALUES($1,$2)', [subscription, customer])
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [target, subscription,
      { entitlement: { catalog_release_id: release, modules: ['liwan_core'], features: { 'users.limit': 8 }, digest: 'a'.repeat(64), compiler_version: 1 }, period_end: '2027-01-01' }, randomUUID()])
    await pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [subscription, target])
    await pool.query("INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'new',$4,$5,'paid','queued',$6,'test',100,'SAR',2)",
      [order, customer, subscription, randomUUID(), target, randomUUID()])
    await fulfill(order)
    const row = (await pool.query("SELECT j.* FROM shared_jobs j JOIN customers c ON c.tenant_id=j.control_tenant_id WHERE c.id=$1 AND j.payload->>'operation'='provision'", [customer])).rows[0]
    return { jobId: row.id as string, tenantId: row.control_tenant_id as string, payload: row.payload, customer, subscription, target, order, login, host: fakeHost() }
  }
  /** One pass of the fulfilment over a paid order; what it says of this one. */
  async function fulfill(order: string) {
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key) VALUES($1,'fulfillment.enqueue',$2,$3)", [randomUUID(), order, randomUUID()])
    return (await processFulfillmentOutbox(pool, { limit: 1000, enrollment: { config: fixture.config } })).find(row => row.order_id === order)
  }
  /** The same failure of a first order. */
  async function failedOrder() {
    await pool.query("UPDATE shared_job_recoveries SET state='failed',error='fixture',completed_at=now() WHERE state='pending'")
    const f = await orderedSetup()
    await expect(runSharedJob(pool, f.jobId, f.host.adapter)).rejects.toThrow('shared_effect_unverified')
    f.host.calls = []
    return f
  }
  /** What the recovery of paid orders does to one whose setup is stuck. */
  const cancel = (f: { order: string }) => pool.query("UPDATE orders SET cancelled=true,payment_state='refund_pending',fulfillment_state='failed' WHERE id=$1", [f.order])
  type Ordered = Awaited<ReturnType<typeof failedOrder>>
  const vendor = { actor_id: 'account:7', kind: 'vendor' as const, customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage' as const] }
  /** Finance rejects the transfer of the first order: it is reversed, and a replacement for the same purchase waits for its payment (`rejectActivated`). */
  async function rejectTransfer(f: Ordered) {
    const replacement = randomUUID()
    await pool.query("UPDATE orders SET payment_state='reversed',fulfillment_state='failed',cancelled=true WHERE id=$1", [f.order])
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent,replaces_order_id)
      SELECT $2,customer_id,subscription_id,kind,quote_id,target_revision_id,'awaiting_payment','not_started',$3,request_digest,due_now_minor,currency,exponent,id FROM orders WHERE id=$1`, [f.order, replacement, `transfer-replacement:${f.order}`])
    return replacement
  }
  /** The customer orders again after the first order was cancelled: a new target, not paid yet (`acceptQuoteOn`). */
  async function orderAgain(f: Ordered, payment = 'awaiting_payment', db: Pick<PoolClient, 'query'> = pool) {
    const target = randomUUID(), order = randomUUID()
    await db.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) SELECT $2,subscription_id,revision+1,snapshot,$3 FROM subscription_revisions WHERE id=$1', [f.target, target, randomUUID()])
    await db.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [f.subscription, target])
    await db.query("INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'new',$4,$5,$6,$7,$8,'test',100,'SAR',2)",
      [order, f.customer, f.subscription, randomUUID(), target, payment, payment === 'paid' ? 'queued' : 'not_started', randomUUID()])
    return order
  }
  /** The same failure of a workspace a Liwan subscription founded. */
  async function failedFounding() {
    await pool.query("UPDATE shared_job_recoveries SET state='failed',error='fixture',completed_at=now() WHERE state='pending'")
    const f = await fixture.create(null, { original: true })
    const host = fakeHost({ foundingExecution: f.adapter.foundingExecution, getFoundingRetryEligibility: f.adapter.getFoundingRetryEligibility })
    await expect(runSharedJob(pool, f.jobId, host.adapter)).rejects.toThrow('shared_effect_unverified')
    expect((await jobRow(f.jobId)).state).toBe('needs_intervention')
    host.calls = []
    return { ...f, host }
  }
  /** Gives the host its closure, which stops for as long as the interrupted write is there, unless the attempt left none (`whileLeft`). */
  function closable(host: Host, options: { whileLeft?: boolean } = {}) {
    const closeFounding = vi.fn<NonNullable<SharedFencedAdapter['closeFounding']>>(async proof => {
      if (host.left && !options.whileLeft) throw new Error('founding_execution_close_unverified')
      return { closed: true, receipt_id: randomUUID(), foundingExecution: proof }
    })
    host.adapter.closeFounding = closeFounding
    return closeFounding
  }
  /** The request ended as `failed` with this code, and neither the host nor the job was touched. */
  async function expectRefused(f: { jobId: string; host: Host }, code: string) {
    const before = await jobRow(f.jobId)
    await work(f.host)
    expect(await outcome(f.jobId)).toEqual({ state: 'failed', error: code })
    expect(f.host.calls).toEqual([])
    expect(await jobRow(f.jobId)).toEqual(before)
  }

  it('cleans the attempt, requeues the same job, and the next run is a new attempt', async () => {
    const f = await failedOrdinary(), failed = await jobRow(f.jobId)
    expect(await ask(f, true)).toEqual({ job_id: f.jobId, state: 'pending', replay: false, founded: false, outcome: 'requeued' })
    expect(await outcome(f.jobId)).toBeUndefined()
    expect(await ask(f)).toMatchObject({ replay: false })
    expect(await ask(f)).toMatchObject({ replay: true })
    await work(f.host)
    expect(f.host.calls).toEqual(['observe', 'clean-up', 'observe'])
    expect(f.host.cleaned[0]).toMatchObject({ job: f.payload, attemptId: failed.attempt_id, fence: Number(failed.fence), controlTenantId: f.tenantId, host: (await onboarding(f.jobId)).host })
    expect(f.host.cleaned[0]).not.toHaveProperty('foundingExecution')
    expect(await outcome(f.jobId)).toEqual({ state: 'requeued', error: null })
    expect(await jobRow(f.jobId)).toMatchObject({ state: 'queued', lease_until: null, attempt_id: failed.attempt_id, payload: failed.payload, journal: { stage: 'prepared' } })
    expect(await onboarding(f.jobId)).toMatchObject({ stage: 'queued', error_code: null, job_id: f.jobId })
    expect(await audits(f.jobId)).toEqual([
      { actor: 'cli:alice', action: 'shared_job.recovery_requested', reason, metadata: { clean_up_attempt_id: failed.attempt_id } },
      { actor: 'shared-worker', action: 'shared_job.recovery_completed', reason: 'requeued', metadata: {} },
    ])
    f.host.fails = false
    expect(await runSharedJob(pool, f.jobId, f.host.adapter)).toMatchObject({ state: 'verified' })
    const verified = await jobRow(f.jobId)
    expect(verified.attempt_id).not.toBe(failed.attempt_id)
    expect(Number(verified.fence)).toBe(Number(failed.fence) + 1)
    expect((await pool.query('SELECT count(*)::int AS n FROM shared_jobs WHERE control_tenant_id=$1', [f.tenantId])).rows[0].n).toBe(1)
  })
  it('closes the job and never cleans when the effect is present and verified', async () => {
    const f = await failedOrdinary()
    f.host.complete = true
    await ask(f); await work(f.host)
    expect(f.host.calls).not.toContain('clean-up')
    expect(await outcome(f.jobId)).toEqual({ state: 'verified', error: null })
    expect((await jobRow(f.jobId)).state).toBe('verified')
  })
  it.each([
    { title: 'is not verified', change: { verified: false }, state: 'still_needs_intervention', error: null },
    { title: 'belongs to another operation', change: { payloadDigest: 'f'.repeat(64) }, state: 'failed', error: 'effect_identity_mismatch' },
  ])('never cleans a present effect that $title', async ({ change, state, error }) => {
    const f = await failedOrdinary(), observe = f.host.adapter.observe
    f.host.complete = true
    f.host.adapter.observe = async job => ({ ...await observe(job) as object, ...change })
    await ask(f); await work(f.host)
    expect(f.host.calls).not.toContain('clean-up')
    expect(await outcome(f.jobId)).toEqual({ state, error })
    expect((await jobRow(f.jobId)).state).toBe('needs_intervention')
  })

  /** Every control-side refusal, with the change that causes it. */
  const REFUSALS = [
    { title: 'an enabled route', code: 'cleanup_route_enabled', change: (f: { tenantId: string }) => force('UPDATE shared_registry_bindings SET enabled=true WHERE control_tenant_id=$1', [f.tenantId]) },
    { title: 'an active onboarding', code: 'cleanup_onboarding_active', change: (f: { jobId: string }) => force("UPDATE shared_onboardings SET stage='active' WHERE job_id=$1", [f.jobId]) },
    { title: 'an onboarding being activated', code: 'cleanup_onboarding_active', change: (f: { jobId: string }) => force("UPDATE shared_onboardings SET stage='activating' WHERE job_id=$1", [f.jobId]) },
    { title: 'a retired route', code: 'tenant_retiring', change: (f: { tenantId: string }) => force('UPDATE shared_registry_bindings SET retired=true WHERE control_tenant_id=$1', [f.tenantId]) },
    { title: 'a binding that names another database', code: 'tenant_binding_mismatch', change: (f: { tenantId: string }) => force("UPDATE shared_registry_bindings SET database_name='liwan_scratch_other',filestore='liwan_scratch_other' WHERE control_tenant_id=$1", [f.tenantId]) },
    { title: 'a job that is queued', code: 'shared_job_not_recoverable', change: (f: { jobId: string }) => pool.query("UPDATE shared_jobs SET state='queued' WHERE id=$1", [f.jobId]) },
    { title: 'a job that is running', code: 'shared_job_not_recoverable', change: (f: { jobId: string }) => pool.query("UPDATE shared_jobs SET state='running' WHERE id=$1", [f.jobId]) },
    { title: 'switched off operations', code: 'tenant_operations_unavailable', change: (f: { tenantId: string }) => pool.query('UPDATE tenants SET operations_enabled=false WHERE id=$1', [f.tenantId]) },
  ]
  const restore = async (f: { jobId: string; tenantId: string }) => {
    await pool.query("UPDATE shared_jobs SET state='verified' WHERE id=$1", [f.jobId])
    await force("UPDATE shared_registry_bindings SET database_name=j.payload#>>'{binding,database}',filestore=j.payload#>>'{binding,database}' FROM shared_jobs j WHERE j.id=$1 AND j.control_tenant_id=shared_registry_bindings.control_tenant_id", [f.jobId])
  }
  it.each(REFUSALS)('refuses $title, when it is asked for and before the worker calls the host', async ({ code, change }) => {
    const f = await failedOrdinary()
    await ask(f); await change(f)
    await expect(ask(f, true)).rejects.toThrow(code)
    await expectRefused(f, code)
    await expect(ask(f)).rejects.toThrow(code)
    await restore(f)
  })
  it.each(REFUSALS)('denies the permit for $title that appeared after the request was taken up', async ({ code, change }) => {
    const f = await failedOrdinary()
    f.host.beforePermit = async () => { await change(f) }
    await ask(f); await work(f.host)
    expect(f.host.cleaned).toEqual([])
    expect(await outcome(f.jobId)).toEqual({ state: 'failed', error: code })
    await restore(f)
  })
  it('refuses an attempt that is no longer the one the request names', async () => {
    const f = await failedOrdinary()
    await ask(f)
    await pool.query('UPDATE shared_jobs SET attempt_id=$2,fence=fence+1 WHERE id=$1', [f.jobId, randomUUID()])
    await expect(ask(f)).rejects.toThrow('shared_job_recovery_pending')
    await expectRefused(f, 'cleanup_attempt_changed')
    await restore(f)
  })
  it('refuses a job that never ran and an operation that is no provision', async () => {
    const f = await fixture.createOrdinary()
    await pool.query("UPDATE shared_jobs SET state='needs_intervention' WHERE id=$1", [f.jobId])
    await expect(ask(f)).rejects.toThrow('cleanup_attempt_missing')
    await restore(f)
    const backup = randomUUID()
    await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,attempt_id,fence) VALUES($1,$2,$3,$4,$5,'vendor',7,'Fixture','needs_intervention',$6,1)",
      [backup, f.tenantId, `fixture-${backup}`, { schemaVersion: 1, operation: 'backup', requestId: backup, binding: f.payload.binding }, 'a'.repeat(64), randomUUID()])
    await expect(ask({ jobId: backup })).rejects.toThrow('cleanup_operation_unsupported')
    await restore({ tenantId: f.tenantId, jobId: backup })
  })
  it('gives the permit only to the request being served: one that was answered meanwhile changes nothing', async () => {
    const f = await failedOrdinary()
    f.host.beforePermit = async () => { await pool.query("UPDATE shared_job_recoveries SET state='failed',error='answered elsewhere',completed_at=now() WHERE job_id=$1", [f.jobId]) }
    await ask(f); await work(f.host)
    expect(f.host.cleaned).toEqual([])
    expect(await outcome(f.jobId)).toEqual({ state: 'failed', error: 'answered elsewhere' })
    expect((await jobRow(f.jobId)).state).toBe('needs_intervention')
    await restore(f)
  })
  it('keeps one pending request: a check and a clean-up never stand in for each other', async () => {
    const f = await failedOrdinary()
    await requestSharedJobRecovery(pool, f.tenantId, f.jobId, actor, reason, 'cli:alice')
    await expect(ask(f)).rejects.toThrow('shared_job_recovery_pending')
    await work(f.host)
    expect(f.host.calls).toEqual(['observe'])
    expect(await outcome(f.jobId)).toEqual({ state: 'still_needs_intervention', error: null })
    await ask(f)
    await expect(requestSharedJobRecovery(pool, f.tenantId, f.jobId, actor, reason, 'cli:alice')).rejects.toThrow('shared_job_recovery_pending')
    await work(f.host)
    expect(await outcome(f.jobId)).toEqual({ state: 'requeued', error: null })
    await restore(f)
  })

  it('resumes after a worker that stopped between the clean-up and the requeue', async () => {
    const f = await failedOrdinary(), observe = f.host.adapter.observe
    f.host.afterCleanUp = () => {
      f.host.adapter.observe = async (_job, onFailure) => { onFailure?.(new Error('shared_worker_stopping')); return { state: 'unknown' } }
    }
    await ask(f)
    await expect(work(f.host)).rejects.toThrow('shared_worker_stopping')
    expect(await outcome(f.jobId)).toEqual({ state: 'pending', error: null })
    expect((await jobRow(f.jobId)).state).toBe('needs_intervention')
    f.host.adapter.observe = observe; f.host.afterCleanUp = () => {}
    await work(f.host)
    expect(await outcome(f.jobId)).toEqual({ state: 'requeued', error: null })
    expect((await jobRow(f.jobId)).state).toBe('queued')
    await restore(f)
  })
  it('requeues and records the outcome together: a connection lost at the end leaves neither', async () => {
    const f = await failedOrdinary()
    await ask(f)
    await pool.query(`CREATE OR REPLACE FUNCTION cleanup_test_fault() RETURNS trigger AS $$ BEGIN
      IF NEW.action = 'shared_job.recovery_completed' THEN RAISE EXCEPTION 'simulated connection loss' USING ERRCODE = '08006'; END IF; RETURN NEW; END $$ LANGUAGE plpgsql`)
    await pool.query('CREATE TRIGGER cleanup_test_fault BEFORE INSERT ON audit_events FOR EACH ROW EXECUTE FUNCTION cleanup_test_fault()')
    try { await expect(work(f.host)).rejects.toThrow('simulated connection loss') } finally { await pool.query('DROP TRIGGER cleanup_test_fault ON audit_events') }
    expect((await jobRow(f.jobId)).state).toBe('needs_intervention')
    expect(await outcome(f.jobId)).toEqual({ state: 'pending', error: null })
    await work(f.host)
    expect((await jobRow(f.jobId)).state).toBe('queued')
    await restore(f)
  })
  it('does not requeue while the host is not proven empty, or when the host refuses', async () => {
    const f = await failedOrdinary()
    f.host.afterCleanUp = () => { f.host.left = true }
    await ask(f); await work(f.host)
    expect(await outcome(f.jobId)).toEqual({ state: 'failed', error: 'effect_not_proven_absent:unknown' })
    expect((await jobRow(f.jobId)).state).toBe('needs_intervention')
    f.host.beforePermit = async () => { throw new Error('provision_completed') }
    await ask(f); await work(f.host)
    expect(await outcome(f.jobId)).toEqual({ state: 'failed', error: 'provision_completed' })
    expect((await jobRow(f.jobId)).state).toBe('needs_intervention')
    await restore(f)
  })
  it('does not requeue when the route was enabled while the host was being cleaned', async () => {
    const f = await failedOrdinary(), observe = f.host.adapter.observe
    f.host.afterCleanUp = () => {
      f.host.adapter.observe = async job => { await force('UPDATE shared_registry_bindings SET enabled=true WHERE control_tenant_id=$1', [f.tenantId]); return observe(job) }
    }
    await ask(f); await work(f.host)
    expect(f.host.cleaned).toHaveLength(1)
    expect(await outcome(f.jobId)).toEqual({ state: 'failed', error: 'cleanup_route_enabled' })
    expect((await jobRow(f.jobId)).state).toBe('needs_intervention')
    await restore(f)
  })
  it('cleans again when the requeued job lost its worker before its own attempt wrote a journal', async () => {
    const f = await failedOrdinary()
    await ask(f); await work(f.host)
    const attempt = randomUUID()
    await pool.query("UPDATE shared_jobs SET state='running',attempt_id=$2,fence=fence+1,lease_until=clock_timestamp()-interval '1 second' WHERE id=$1", [f.jobId, attempt])
    await expireSharedLeases(pool)
    await ask(f); await work(f.host)
    expect(f.host.cleaned.at(-1)).toMatchObject({ attemptId: attempt })
    expect(await outcome(f.jobId)).toEqual({ state: 'requeued', error: null })
    await restore(f)
  })

  it('cleans a founded job with its proof\'s own fence, never requeues it, and the closure can then finish', async () => {
    const f = await failedFounding()
    const execution = (await readFoundingExecution(pool, f.jobId))!
    expect(execution.state).toBe('closing')
    const closeFounding = closable(f.host)
    await processFoundingClosures(pool, f.config, f.host.adapter)
    expect(closeFounding).toHaveBeenCalledTimes(1)
    expect((await readFoundingExecution(pool, f.jobId))!.state).toBe('closing')

    // An expired lease raises the job's fence above the one the source granted.
    await pool.query('UPDATE shared_jobs SET fence=fence+1 WHERE id=$1', [f.jobId])
    expect(await ask(f)).toMatchObject({ founded: true, outcome: 'cleaned' })
    await work(f.host)
    expect(f.host.cleaned[0]).toMatchObject({ attemptId: execution.binding.attempt_id, fence: execution.binding.fence, foundingExecution: { binding: execution.binding, grant: execution.grant } })
    expect(await outcome(f.jobId)).toEqual({ state: 'cleaned', error: null })
    expect(await jobRow(f.jobId)).toMatchObject({ state: 'needs_intervention', journal: { stage: 'needs_intervention' } })
    await expect(runSharedJob(pool, f.jobId, f.host.adapter)).rejects.toThrow('shared_job_not_claimable')

    await closures(f.host)
    expect((await readFoundingExecution(pool, f.jobId))!.state).toBe('closed')
    // The route is retired by then, so there is nothing more to ask for.
    await expect(ask(f)).rejects.toThrow('tenant_retiring')
    expect(await outcome(f.jobId)).toEqual({ state: 'cleaned', error: null })
  })

  /** Every route of the tenant as the database holds it, and whether the release and the backups still list its database. */
  const route = async (f: { tenantId: string }) => (await pool.query('SELECT enabled,retired,registry_revision::int AS revision FROM shared_registry_bindings WHERE control_tenant_id=$1', [f.tenantId])).rows[0]
  const listed = (f: { payload: { binding: { database: string } } }) => {
    const resolver = fileURLToPath(new URL('../../../../deploy/shared/backup-binding.mjs', import.meta.url))
    const rows = JSON.parse(execFileSync('node', [resolver, '--list', fixture.config.tenantRegistryPath!], { encoding: 'utf8' })) as { database: string }[]
    return rows.some(row => row.database === f.payload.binding.database)
  }
  /** The two maintenance steps of the worker: the due closures, then the routes of every cleaned job. */
  const closures = async (host: Host, log = vi.fn()) => {
    await processFoundingClosures(pool, fixture.config, host.adapter, { log })
    await retireCleanedRoutes(pool, fixture.config.tenantRegistryPath!).catch(log)
  }
  const retire = (f: { tenantId: string }) => retireCleanedRoute(pool, fixture.config.tenantRegistryPath!, f.tenantId)
  /** A founding that was cleaned first and closed after it, short of the retirement: the closure's last step is left to the test. */
  async function cleanedAndClosed() {
    const f = await failedFounding()
    closable(f.host)
    await ask(f); await work(f.host)
    await force("UPDATE billing_source_founding_executions SET state='closed',closure_receipt_id=$2 WHERE job_id=$1", [f.jobId, randomUUID()])
    return f
  }

  it('retires the route once the founding is cleaned and then closed, and the backup list drops the database', async () => {
    const f = await failedFounding()
    closable(f.host)
    await closures(f.host)
    await ask(f); await work(f.host)
    // Cleaned, and the execution is still closing: nothing is retired yet.
    expect(await route(f)).toEqual({ enabled: false, retired: false, revision: 1 })
    expect(listed(f)).toBe(true)
    await expect(retire(f)).rejects.toThrow('cleaned_route_not_retirable')
    // The worker's pass waits for it in silence.
    await retireCleanedRoutes(pool, fixture.config.tenantRegistryPath!)
    await closures(f.host)
    expect((await readFoundingExecution(pool, f.jobId))!.state).toBe('closed')
    expect(await route(f)).toEqual({ enabled: false, retired: true, revision: 2 })
    expect(listed(f)).toBe(false)
    const revision = (await pool.query('SELECT revision::int AS n FROM shared_registry_state')).rows[0].n
    const log = vi.fn()
    await closures(f.host, log)
    expect(await retire(f)).toBe(false)
    expect(log).not.toHaveBeenCalled()
    expect((await pool.query('SELECT revision::int AS n FROM shared_registry_state')).rows[0].n).toBe(revision)
  })
  it('retires the route of a founding that was closed first and cleaned later, and only then', async () => {
    const f = await failedFounding()
    closable(f.host, { whileLeft: true })
    await closures(f.host)
    expect((await readFoundingExecution(pool, f.jobId))!.state).toBe('closed')
    expect(await route(f)).toMatchObject({ retired: false })
    await expect(retire(f)).rejects.toThrow('cleaned_route_not_retirable')
    expect(listed(f)).toBe(true)
    await ask(f); await work(f.host)
    expect(await outcome(f.jobId)).toEqual({ state: 'cleaned', error: null })
    await closures(f.host)
    expect(await route(f)).toMatchObject({ enabled: false, retired: true })
    expect(listed(f)).toBe(false)
  })
  it.each([
    { title: 'an enabled route', change: (f: { tenantId: string }) => force('UPDATE shared_registry_bindings SET enabled=true WHERE control_tenant_id=$1', [f.tenantId]) },
    { title: 'an active onboarding', change: (f: { jobId: string }) => force("UPDATE shared_onboardings SET stage='active',founding=NULL WHERE job_id=$1", [f.jobId]) },
    { title: 'an onboarding being activated', change: (f: { jobId: string }) => force("UPDATE shared_onboardings SET stage='activating' WHERE job_id=$1", [f.jobId]) },
    { title: 'a job that left needs_intervention', change: (f: { jobId: string }) => pool.query("UPDATE shared_jobs SET state='queued' WHERE id=$1", [f.jobId]) },
    { title: 'a job with another attempt than the cleaned one', change: (f: { jobId: string }) => pool.query('UPDATE shared_jobs SET attempt_id=gen_random_uuid() WHERE id=$1', [f.jobId]) },
    { title: 'a clean-up of another attempt', change: (f: { jobId: string }) => pool.query('UPDATE shared_job_recoveries SET clean_up_attempt_id=gen_random_uuid() WHERE job_id=$1', [f.jobId]) },
    { title: 'an execution of another attempt than the cleaned one', change: async (f: { jobId: string }) => {
      await pool.query('UPDATE shared_jobs SET attempt_id=gen_random_uuid() WHERE id=$1', [f.jobId])
      await pool.query('UPDATE shared_job_recoveries r SET clean_up_attempt_id=j.attempt_id FROM shared_jobs j WHERE j.id=r.job_id AND j.id=$1', [f.jobId])
    } },
    { title: 'a clean-up asked for again', change: (f: { jobId: string }) => pool.query("UPDATE shared_job_recoveries SET state='pending',completed_at=NULL WHERE job_id=$1", [f.jobId]) },
    { title: 'an execution that is not closed', change: (f: { jobId: string }) => force("UPDATE billing_source_founding_executions SET state='confirmed_held',closure_receipt_id=NULL WHERE job_id=$1", [f.jobId]) },
    { title: 'a route with another host', change: (f: { tenantId: string }) => force("UPDATE shared_registry_bindings SET host='other.retry.test' WHERE control_tenant_id=$1", [f.tenantId]) },
  ])('never retires $title', async ({ change }) => {
    const f = await cleanedAndClosed()
    await change(f)
    const before = await route(f), log = vi.fn()
    await expect(retire(f)).rejects.toThrow('cleaned_route_not_retirable')
    await closures(f.host, log)
    expect(await route(f)).toEqual(before)
    await force('UPDATE shared_registry_bindings b SET enabled=false,host=o.host FROM shared_onboardings o WHERE o.control_tenant_id=b.control_tenant_id AND b.control_tenant_id=$1', [f.tenantId])
  })
  it('keeps the route of a requeued job, and still lets nobody else retire one', async () => {
    const f = await failedOrdinary()
    await ask(f); await work(f.host)
    await closures(f.host)
    expect(await route(f)).toEqual({ enabled: false, retired: false, revision: 1 })
    expect(listed(f)).toBe(true)
    await expect(retire(f)).rejects.toThrow('cleaned_route_not_retirable')
    const row = (await pool.query('SELECT host,tenant_id,database_name FROM shared_registry_bindings WHERE control_tenant_id=$1', [f.tenantId])).rows[0]
    const revision = (await pool.query('SELECT revision::int AS n FROM shared_registry_state')).rows[0].n
    await expect(publishRegistryMutation(pool, fixture.config.tenantRegistryPath!, { issuer: vendorActorIssuer('founding-retry-ordinary'), actorUid: 7 }, { controlTenantId: f.tenantId, expectedSnapshotRevision: revision,
      target: { host: row.host, tenantId: row.tenant_id, database: row.database_name, filestore: row.database_name, enabled: false, retired: true, registryRevision: 2 }, reason: 'Retire by hand' })).rejects.toThrow('tenant_retiring')
    await restore(f)
  })
  it('cleans the job of a cancelled order without queueing it, and retires its route', async () => {
    const f = await failedOrder(), before = await jobRow(f.jobId)
    await cancel(f)
    expect(await ask(f)).toMatchObject({ founded: false, outcome: 'cleaned' })
    await work(f.host)
    expect(f.host.cleaned).toHaveLength(1)
    expect(f.host.cleaned[0]).not.toHaveProperty('foundingExecution')
    expect(await outcome(f.jobId)).toEqual({ state: 'cleaned', error: null })
    expect(await jobRow(f.jobId)).toEqual(before)
    expect(listed(f)).toBe(true)
    await closures(f.host)
    expect(await route(f)).toEqual({ enabled: false, retired: true, revision: 2 })
    expect(listed(f)).toBe(false)
  })
  it('queues the job of a live order again and keeps its route', async () => {
    const f = await failedOrder()
    expect(await ask(f)).toMatchObject({ founded: false, outcome: 'requeued' })
    await work(f.host)
    expect(await outcome(f.jobId)).toEqual({ state: 'requeued', error: null })
    expect((await jobRow(f.jobId)).state).toBe('queued')
    await closures(f.host)
    expect(await route(f)).toEqual({ enabled: false, retired: false, revision: 1 })
    expect(listed(f)).toBe(true)
    await restore(f)
  })
  it('decides by the order as it stands when the host is clean, not when the clean-up was asked for', async () => {
    const f = await failedOrder()
    f.host.beforePermit = async () => { await cancel(f) }
    expect(await ask(f)).toMatchObject({ outcome: 'requeued' })
    await work(f.host)
    expect(await outcome(f.jobId)).toEqual({ state: 'cleaned', error: null })
    expect((await jobRow(f.jobId)).state).toBe('needs_intervention')
    await closures(f.host)
    expect(await route(f)).toMatchObject({ retired: true })
  })
  it.each([
    { title: 'the replacement of a rejected transfer', open: rejectTransfer },
    { title: 'a new order after the first was cancelled', open: async (f: Ordered) => { await cancel(f); return orderAgain(f) } },
  ])('queues the job again while $title waits for its payment, and builds the workspace once it is paid', async ({ open }) => {
    const f = await failedOrder(), order = await open(f)
    expect(await ask(f)).toMatchObject({ outcome: 'requeued' })
    await work(f.host)
    expect(await outcome(f.jobId)).toEqual({ state: 'requeued', error: null })
    await closures(f.host)
    expect(await route(f)).toEqual({ enabled: false, retired: false, revision: 1 })
    // Nothing else may be picked: the dispatcher takes the oldest job it can run.
    await pool.query("UPDATE shared_jobs SET state='verified' WHERE id<>$1 AND state IN ('queued','needs_intervention')", [f.jobId])
    f.host.fails = false
    expect(await dispatchSharedOnce(pool, f.host.adapter)).toEqual({ state: 'idle' })
    expect((await jobRow(f.jobId)).state).toBe('queued')
    await pool.query("UPDATE orders SET payment_state='paid',fulfillment_state='queued' WHERE id=$1", [order])
    expect(await fulfill(order)).toEqual({ order_id: order, reason: 'enrollment_pending' })
    expect(await dispatchSharedOnce(pool, f.host.adapter)).toMatchObject({ state: 'verified' })
  })
  it.each(['refund_pending', 'refunded', 'reversed'])('ends cleaned for an order whose payment is %s, also when it is not marked cancelled', async payment => {
    const f = await failedOrder()
    await pool.query('UPDATE orders SET payment_state=$2 WHERE id=$1', [f.order, payment])
    expect(await ask(f)).toMatchObject({ outcome: 'cleaned' })
    await restore(f)
  })
  it('does not wait for an open order that is no first order: none of those can ask for a workspace', async () => {
    const f = await failedOrder()
    await cancel(f)
    await pool.query("UPDATE orders SET kind='renewal' WHERE id=$1", [await orderAgain(f)])
    expect(await ask(f)).toMatchObject({ outcome: 'cleaned' })
    await restore(f)
  })
  it('queues the job again while a paid order is not linked to the workspace yet', async () => {
    const f = await failedOrder()
    await pool.query('UPDATE subscriptions SET tenant_id=NULL,revision=revision+1 WHERE id=$1', [f.subscription])
    await pool.query('UPDATE customers SET tenant_id=NULL WHERE id=$1', [f.customer])
    expect(await ask(f)).toMatchObject({ outcome: 'requeued' })
    await restore(f)
  })
  it('waits for an order that is being accepted while it decides, and queues the job again for it', async () => {
    const f = await failedOrder(), observe = f.host.adapter.observe, accepting = await pool.connect()
    await cancel(f)
    await ask(f)
    try {
      f.host.afterCleanUp = () => {
        // The last observation: only the deciding transaction is left. The customer is locked first, as `acceptQuoteOn` does.
        f.host.adapter.observe = async job => {
          await accepting.query('BEGIN')
          await accepting.query('SELECT id FROM customers WHERE id=$1 FOR UPDATE', [f.customer])
          await orderAgain(f, 'awaiting_payment', accepting)
          return observe(job)
        }
      }
      let decided = false
      const working = work(f.host).finally(() => { decided = true })
      // The order is committed only once the decision waits for the customer's lock, or was taken without it.
      const waits = async () => (await pool.query("SELECT 1 FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query LIKE 'SELECT id FROM customers WHERE enrollment_request_id%'")).rowCount
      await vi.waitFor(async () => { if (!decided && !await waits()) throw new Error('not decided and not waiting yet') }, { timeout: 20_000, interval: 20 })
      await accepting.query('COMMIT')
      await working
    } finally { await accepting.query('ROLLBACK'); accepting.release() }
    expect(await outcome(f.jobId)).toEqual({ state: 'requeued', error: null })
    expect((await jobRow(f.jobId)).state).toBe('queued')
    await restore(f)
  })
  it('ends cleaned when the unpaid replacement is cancelled before the clean-up', async () => {
    const f = await failedOrder()
    await cancelOrder(pool, { order_id: await rejectTransfer(f), principal: vendor, reason: 'The customer will not pay' })
    expect(await ask(f)).toMatchObject({ outcome: 'cleaned' })
    await work(f.host); await closures(f.host)
    expect(await route(f)).toMatchObject({ retired: true })
  })
  it('leaves a job waiting when its replacement is cancelled after the requeue, until the same customer record has a paid first order again', async () => {
    const f = await failedOrder(), replacement = await rejectTransfer(f)
    await ask(f); await work(f.host)
    await cancelOrder(pool, { order_id: replacement, principal: vendor, reason: 'The customer will not pay' })
    await pool.query("UPDATE shared_jobs SET state='verified' WHERE id<>$1 AND state IN ('queued','needs_intervention')", [f.jobId])
    f.host.fails = false
    // A new customer record gets a setup of its own and leaves this one where it is.
    const fresh = await orderedSetup(f.login)
    fresh.host.fails = false
    expect(await dispatchSharedOnce(pool, fresh.host.adapter)).toMatchObject({ state: 'verified' })
    expect(await dispatchSharedOnce(pool, f.host.adapter)).toEqual({ state: 'idle' })
    await closures(f.host)
    expect((await jobRow(f.jobId)).state).toBe('queued')
    expect(await route(f)).toMatchObject({ retired: false })
    expect(listed(f)).toBe(true)
    await expect(ask(f)).rejects.toThrow('shared_job_not_recoverable')
    await expect(requestSharedJobRecovery(pool, f.tenantId, f.jobId, actor, reason)).rejects.toThrow('shared_job_not_recoverable')
    const again = await orderAgain(f, 'paid')
    expect(await fulfill(again)).toEqual({ order_id: again, reason: 'enrollment_pending' })
    expect(await dispatchSharedOnce(pool, f.host.adapter)).toMatchObject({ state: 'verified' })
    expect((await jobRow(f.jobId)).state).toBe('verified')
  })
  it('keeps the route of a cleaned job for as long as a later order is open, and retires it after', async () => {
    const f = await failedOrder(), log = vi.fn()
    await cancel(f)
    await ask(f); await work(f.host)
    expect(await outcome(f.jobId)).toEqual({ state: 'cleaned', error: null })
    const order = await orderAgain(f)
    await expect(retire(f)).rejects.toThrow('cleaned_route_not_retirable')
    await retireCleanedRoutes(pool, fixture.config.tenantRegistryPath!)
    expect(await route(f)).toMatchObject({ retired: false })
    await expect(ask(f)).rejects.toThrow('shared_job_cleaned')
    await pool.query('UPDATE orders SET cancelled=true WHERE id=$1', [order])
    await closures(f.host, log)
    expect(await route(f)).toMatchObject({ retired: true })
  })
  it('delivers no later order of a customer whose setup was cleaned, and a new customer record gets its own workspace and address', async () => {
    const f = await failedOrder()
    await cancel(f)
    await ask(f); await work(f.host); await closures(f.host)
    const again = await orderAgain(f, 'paid')
    expect(await fulfill(again)).toEqual({ order_id: again, reason: 'provision_needs_intervention' })
    expect((await pool.query('SELECT count(*)::int AS n FROM shared_onboardings o JOIN customers c ON c.enrollment_request_id=o.request_id WHERE c.id=$1', [f.customer])).rows[0].n).toBe(1)
    const fresh = await orderedSetup(f.login)
    expect(fresh.tenantId).not.toBe(f.tenantId)
    expect((await onboarding(fresh.jobId)).host).not.toBe((await onboarding(f.jobId)).host)
    fresh.host.fails = false
    expect(await runSharedJob(pool, fresh.jobId, fresh.host.adapter)).toMatchObject({ state: 'verified' })
  })
  it('queues the job of a vendor account that lost its grant again: the grant can come back, and the job waits for it', async () => {
    const f = await failedOrdinary()
    await pool.query("UPDATE vendor_accounts SET status='disabled' WHERE id=7")
    try {
      expect(await ask(f)).toMatchObject({ outcome: 'requeued' })
      await work(f.host)
      expect(await outcome(f.jobId)).toEqual({ state: 'requeued', error: null })
    } finally { await pool.query("UPDATE vendor_accounts SET status='active' WHERE id=7") }
    await restore(f)
  })
  it.each([
    { title: 'an enabled route', change: (f: { tenantId: string }) => force('UPDATE shared_registry_bindings SET enabled=true WHERE control_tenant_id=$1', [f.tenantId]) },
    { title: 'an active onboarding', change: (f: { jobId: string }) => force("UPDATE shared_onboardings SET stage='active' WHERE job_id=$1", [f.jobId]) },
    { title: 'the outcome requeued', change: (f: { jobId: string }) => pool.query("UPDATE shared_job_recoveries SET state='requeued' WHERE job_id=$1", [f.jobId]) },
    { title: 'a founding digest and no execution', change: (f: { jobId: string }) => force("UPDATE shared_onboardings SET founding='{}',founding_sha256=repeat('b',64) WHERE job_id=$1", [f.jobId]) },
  ])('never retires the route of a cancelled order with $title', async ({ change }) => {
    const f = await failedOrder()
    await cancel(f)
    await ask(f); await work(f.host)
    await change(f)
    const before = await route(f)
    await expect(retire(f)).rejects.toThrow('cleaned_route_not_retirable')
    await closures(f.host)
    expect(await route(f)).toEqual(before)
    await force('UPDATE shared_registry_bindings SET enabled=false WHERE control_tenant_id=$1', [f.tenantId])
    await pool.query("UPDATE shared_job_recoveries SET state='failed',error='fixture' WHERE job_id=$1", [f.jobId])
    await restore(f)
  })
  it('keeps the outcome of a cleaned attempt: no later request replaces it before the route is retired', async () => {
    const f = await failedFounding()
    closable(f.host)
    await ask(f); await work(f.host)
    const stored = async () => (await pool.query('SELECT * FROM shared_job_recoveries WHERE job_id=$1', [f.jobId])).rows[0]
    const before = await stored()
    expect(before.state).toBe('cleaned')
    for (const dryRun of [true, false]) {
      await expect(requestSharedJobRecovery(pool, f.tenantId, f.jobId, actor, reason, 'cli:alice', dryRun)).rejects.toThrow('shared_job_cleaned')
      await expect(ask(f, dryRun)).rejects.toThrow('shared_job_cleaned')
    }
    expect(await stored()).toEqual(before)
    await closures(f.host)
    expect(await route(f)).toMatchObject({ retired: true })
    await expect(requestSharedJobRecovery(pool, f.tenantId, f.jobId, actor, reason)).rejects.toThrow('shared_job_cleaned')
  })
  it('accepts a request for a job whose cleaned outcome belongs to an earlier attempt', async () => {
    const f = await failedOrder()
    await cancel(f)
    await ask(f); await work(f.host)
    await pool.query('UPDATE shared_jobs SET attempt_id=gen_random_uuid(),fence=fence+1 WHERE id=$1', [f.jobId])
    expect(await requestSharedJobRecovery(pool, f.tenantId, f.jobId, actor, reason)).toMatchObject({ state: 'pending', replay: false })
    await restore(f)
  })
  it('goes on to the next route when one cannot be retired', async () => {
    const stuck = await failedOrder(), next = await failedOrder()
    for (const f of [stuck, next]) { await cancel(f); await ask(f); await work(f.host) }
    await force("UPDATE shared_onboardings SET stage='activating' WHERE job_id=$1", [stuck.jobId])
    // One error for the whole pass, after it: the worker's maintenance runner limits how often that is logged.
    const failure = await retireCleanedRoutes(pool, fixture.config.tenantRegistryPath!).catch((error: unknown) => error)
    expect(failure).toBeInstanceOf(AggregateError)
    expect(failure).toMatchObject({ message: `cleaned_routes_not_retired: ${stuck.jobId} cleaned_route_not_retirable`, errors: [{ message: 'cleaned_route_not_retirable' }] })
    expect(await route(stuck)).toMatchObject({ retired: false })
    expect(await route(next)).toMatchObject({ retired: true })
    await restore(stuck)
  })
  it('reaches a route behind any number that are refused on every pass', async () => {
    const account = { issuer: vendorActorIssuer('founding-retry-ordinary'), actorUid: 7 }, refused: string[] = []
    for (let n = 0; n < 21; n++) {
      const { id } = await stuckProvisionJob(pool, account, account)
      await force("UPDATE shared_onboardings SET stage='activating' WHERE job_id=$1", [id])
      await pool.query("INSERT INTO shared_job_recoveries(job_id,issuer,actor_uid,reason,state,completed_at,clean_up_attempt_id) SELECT id,'operator',0,'Refused on every pass','cleaned',now()-interval '1 day',attempt_id FROM shared_jobs WHERE id=$1", [id])
      refused.push(id)
    }
    const f = await failedOrder()
    await cancel(f); await ask(f); await work(f.host)
    await expect(retireCleanedRoutes(pool, fixture.config.tenantRegistryPath!)).rejects.toMatchObject({ errors: { length: 21 } })
    expect(await route(f)).toMatchObject({ retired: true })
    await pool.query("UPDATE shared_jobs SET state='verified' WHERE id=ANY($1)", [refused])
  })
  it('keeps the address of a cleaned founding taken', async () => {
    const f = await cleanedAndClosed()
    const slugs = async () => (await pool.query("SELECT s.slug,s.state FROM workspace_slugs s JOIN shared_onboardings o ON split_part(o.host,'.',1)=s.slug WHERE o.job_id=$1", [f.jobId])).rows
    const before = await slugs()
    expect(before).toEqual([{ slug: expect.any(String), state: 'active' }])
    await closures(f.host)
    expect(await route(f)).toMatchObject({ retired: true })
    expect(await slugs()).toEqual(before)
  })
  it.each([
    { title: 'without an execution', change: async () => {}, original: false },
    { title: 'whose execution was already delivered', change: (id: string) => force("UPDATE billing_source_founding_executions SET state='delivered' WHERE job_id=$1", [id]), original: true },
    { title: 'whose execution is another attempt', change: (id: string) => force('UPDATE billing_source_founding_executions SET attempt_id=$2 WHERE job_id=$1', [id, randomUUID()]), original: true },
    { title: 'whose grant was never received', change: (id: string) => force('UPDATE billing_source_founding_executions SET execution_id=NULL,generation=NULL,deadline_at=NULL WHERE job_id=$1', [id]), original: true },
  ])('refuses a founded job $title', async ({ change, original }) => {
    const f = original ? await failedFounding() : { ...await fixture.create('started'), host: fakeHost() }
    await change(f.jobId)
    await expect(ask(f)).rejects.toThrow('cleanup_founding_unproven')
    expect(await outcome(f.jobId)).toBeUndefined()
  })
  it('treats a workspace a subscription feeds as founded even when its job carries no founding payload', async () => {
    const f = await failedOrdinary()
    await force("INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,'billing_source') ON CONFLICT(control_tenant_id) DO UPDATE SET source='billing_source'", [f.tenantId])
    await expect(ask(f)).rejects.toThrow('cleanup_founding_unproven')
    await force('DELETE FROM entitlement_state WHERE control_tenant_id=$1', [f.tenantId])
    await restore(f)
  })
  it('refuses a customer whose workspace is being deleted', async () => {
    const f = await failedFounding()
    await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome)
      SELECT gen_random_uuid(),id,'deleting',now(),'t',now(),'t',now(),now(),now(),now(),'{}',repeat('a',64),'cancelled' FROM customers WHERE tenant_id=$1`, [f.tenantId])
    await expect(ask(f)).rejects.toThrow('tenant_retiring')
  })
  it('is asked for with operation-retry --clean-up, which says what follows', async () => {
    const ordinary = await failedOrdinary(), lines: string[] = []
    const cli = (id: string, ...rest: string[]) => operationRetry({ pool, config: fixture.config, out: line => { lines.push(line) } },
      [id, '--clean-up', '--confirm', id, '--reason', reason, '--operator', 'alice', ...rest])
    await cli(ordinary.jobId, '--dry-run')
    expect(await outcome(ordinary.jobId)).toBeUndefined()
    await cli(ordinary.jobId); await cli(ordinary.jobId)
    const founded = await failedFounding()
    await cli(founded.jobId)
    expect(lines).toEqual([
      `dry run: would request the clean-up: shared job ${ordinary.jobId} will be cleaned and queued again`,
      `clean-up requested: shared job ${ordinary.jobId} will be cleaned and queued again`,
      `clean-up of shared job ${ordinary.jobId} is already requested`,
      `clean-up requested: shared job ${founded.jobId} will be cleaned and not queued again, because a subscription founded it`,
    ])
    await restore(ordinary)
  })
  it('stores a clean-up outcome only on a clean-up request', async () => {
    const f = await failedOrdinary()
    await requestSharedJobRecovery(pool, f.tenantId, f.jobId, actor, reason)
    for (const state of ['requeued', 'cleaned']) {
      await expect(pool.query('UPDATE shared_job_recoveries SET state=$2,completed_at=now() WHERE job_id=$1', [f.jobId, state])).rejects.toThrow('shared_job_recoveries_clean_up_check')
    }
    await restore(f)
  })
})
