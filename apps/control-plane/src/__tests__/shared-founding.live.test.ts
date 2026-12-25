import { randomUUID } from 'node:crypto'
import { existsSync } from 'node:fs'
import { mkdtemp, readFile, realpath, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool, type PoolClient } from 'pg'
import { MAPPING, snapshotOf } from '../billing-source/__tests__/support.js'
import { recordPaidInvoice, resolveHeldCredits } from '../billing-source/credits.js'
import { bindSubscription } from '../billing-source/handover.js'
import type { Config } from '../config.js'
import { transaction } from '../db.js'
import { declareWriter } from '../entitlements/source.js'
import { commercialEnrollmentActor, commercialProvisionAuthoritySql } from '../shared/commercial-enrollment-authority.js'
import { openEffectChannel } from '../shared/effect-channel.js'
import { foundingDigest, type FoundingPayload } from '../shared/founding-payload.js'
import { dispatchSharedOnce } from '../shared/job-dispatcher.js'
import { recoverSharedJob } from '../shared/job-worker.js'
import { createOdooAdapter, reconcileOdooOnboardings } from '../shared/odoo-adapter.js'
import { foundedStageOf, foundingSkippedOf, generatedWorkspaceSlug, publishOnboarding, requireOnboardingAuthority, reserveOnboarding } from '../shared/onboarding.js'
import { hostOperatorActor } from '../shared/registry-store.js'
import { loadSharedRuntimeConfig } from '../shared/runtime-config.js'
import { setup, url } from './commercial-helpers.js'

vi.mock('../shared/effect-channel.js', () => ({ openEffectChannel: vi.fn() }))

const suite = url ? describe : describe.skip
const PAYLOAD: FoundingPayload = { supportAccount: { name: 'فريق ليوان', login: 'team@liwan.test' }, profile: { legalName: 'شركة "المدار" للتجارة', city: 'الرياض' }, logo: { contentType: 'image/png', dataBase64: 'iVBORw0KGgo=' } }

// Its own database: the worker's passes read every job and onboarding there is.
suite('a workspace founded from a Liwan subscription', () => {
  const dbName = `liwan_control_scratch_founded${randomUUID().slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool, config: Config, catalogVersion: string
  let created = false, counter = 0

  /** The effect gate, over what it has built. It refuses a payload its job does not name, as `require_founding_digest` does. */
  const gate = { built: new Set<string>(), requests: [] as Record<string, any>[], dies: false, during: async () => {} }
  const gateAnswers = async (request: Record<string, any>, say: (line: unknown) => void, permitted: Promise<void>): Promise<number> => {
    if (request.job.foundingSha256 !== (request.founding && foundingDigest(request.founding))) { say({ error_code: 'shared_effect_unverified' }); return 1 }
    const database = request.job.binding.database
    if (request.action === 'observe') {
      say({ result: gate.built.has(database) ? { state: 'present', binding: request.job.binding, businessKey: request.businessKey, payloadDigest: request.payloadDigest, verified: true, foundingSkipped: ['logo'] } : { state: 'absent' } })
      return 0
    }
    say({ permit: 'runtime' })
    await permitted
    await gate.during()
    gate.built.add(database)
    if (gate.dies) return 1
    say({ result: { applied: true, foundingSkipped: ['logo'] } })
    return 0
  }

  beforeAll(async () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName), max: 12 })
    catalogVersion = (await setup(pool)).version
    const root = await realpath(await mkdtemp(join(tmpdir(), 'liwan-founded-')))
    const runtime = { schemaVersion: 1, projectName: 'liwan-saas-founded', composeFile: join(root, 'compose.yml'), envFile: join(root, 'runtime.env'), stateDir: root, domainSuffix: 'founded.test' }
    await writeFile(runtime.composeFile, 'services: {}\n'); await writeFile(runtime.envFile, '')
    await writeFile(join(root, 'runtime.json'), JSON.stringify(runtime))
    config = { installationId: `founded-${randomUUID()}`, repositoryRoot: fileURLToPath(new URL('../../../..', import.meta.url)), python: 'python3', sharedRuntimeConfigPath: join(root, 'runtime.json'), tenantRegistryPath: join(root, 'registry.json') } as Config
  })
  beforeEach(() => {
    Object.assign(gate, { requests: [], dies: false, during: async () => {} })
    vi.mocked(openEffectChannel).mockImplementation(input => {
      let permit = () => {}, closed = false
      const permitted = new Promise<void>(resolve => { permit = resolve })
      const close = (code: number | null) => { if (!closed) { closed = true; input.onClose(code) } }
      const request = JSON.parse(JSON.stringify(input.request))
      gate.requests.push(request)
      setImmediate(() => { void gateAnswers(request, line => { if (!closed) input.onLine(JSON.stringify(line)) }, permitted).then(close) })
      return { send: () => permit(), stop: () => close(null) }
    })
  })
  afterAll(async () => {
    vi.unstubAllEnvs()
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName} WITH (FORCE)`) } finally { await admin.end() }
  })

  const actorOf = (requestId: string) => commercialEnrollmentActor(config, requestId)
  const inputOf = (requestId: string) => ({ request_id: requestId, name: 'Founded company', admin_name: 'First admin', admin_login: `${requestId}@example.test`, slug: generatedWorkspaceSlug(requestId),
    catalog_version: catalogVersion, catalog_tier: 'core', reason: 'Found the workspace of a Liwan subscription' })
  const reserveOn = (client: PoolClient, requestId: string, founding = PAYLOAD) =>
    reserveOnboarding(client, { runtime: loadSharedRuntimeConfig(config.sharedRuntimeConfigPath!), actor: actorOf(requestId), input: inputOf(requestId), founding })

  type Founded = { requestId: string; subscriptionId: string; customerId: string; customerRef: string }
  /** The reservation transaction of the billing source: subscription, customer, onboarding, binding, entitlement state, then the authority. */
  async function reserve(): Promise<Founded> {
    const requestId = randomUUID(), customerId = randomUUID(), customerRef = `CUST-${requestId}`, id = Date.now() * 10 + ++counter
    await pool.query("INSERT INTO billing_source_subscriptions(subscription_id,revision,snapshot,origin,founding_mode) VALUES($1,1,$2,'pull','auto')",
      [id, JSON.stringify(snapshotOf({ id, revision: 1, status: 'active', customer: { id, external_ref: customerRef } }))])
    await transaction(pool, async client => {
      await client.query('SELECT 1 FROM billing_source_subscriptions WHERE subscription_id=$1 FOR UPDATE', [id])
      await client.query('INSERT INTO customers(id,name,admin_login,enrollment_request_id) VALUES($1,$2,$3,$4)', [customerId, 'Founded company', `${requestId}@example.test`, requestId])
      await reserveOn(client, requestId)
      await client.query('UPDATE customers SET tenant_id=$2 WHERE id=$1', [customerId, requestId])
      await bindSubscription(client, { subscriptionId: String(id), tenantId: requestId })
      await declareWriter(client, 'billing_source')
      await client.query("INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,'billing_source')", [requestId])
      await requireOnboardingAuthority(client, actorOf(requestId))
    })
    return { requestId, subscriptionId: String(id), customerId, customerRef }
  }
  const publish = (requestId: string, on = pool) => publishOnboarding(on, config, actorOf(requestId), requestId)
  const onboarding = async (requestId: string) => (await pool.query('SELECT stage,job_id,founding,founding_sha256,error_code FROM shared_onboardings WHERE request_id=$1', [requestId])).rows[0]
  const counts = async (requestId: string) => (await pool.query(`SELECT (SELECT count(*)::int FROM tenants WHERE id=$1) AS tenants,(SELECT count(*)::int FROM shared_onboardings WHERE request_id=$1) AS onboardings,
    (SELECT count(*)::int FROM shared_registry_bindings WHERE control_tenant_id=$1) AS bindings,(SELECT count(*)::int FROM shared_jobs WHERE control_tenant_id=$1) AS jobs`, [requestId])).rows[0]
  const setStatus = (founded: Founded, status: string) => pool.query("UPDATE billing_source_subscriptions SET snapshot=jsonb_set(snapshot,'{status}',to_jsonb($2::text)) WHERE subscription_id=$1", [founded.subscriptionId, status])
  const retire = (customerId: string) => pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
    VALUES($1,$2,'deleting',now(),'test',now(),'test',now(),now(),now(),now(),'{}',$3,'not_cancellable','no_subscription')`, [randomUUID(), customerId, 'a'.repeat(64)])
  const adapter = () => createOdooAdapter(pool, config, new AbortController().signal)
  const jobOf = async (requestId: string) => (await pool.query("SELECT * FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='provision'", [requestId])).rows[0]
  /** Worker ticks until the workspace's job has run. */
  async function build(requestId: string) {
    while ((await jobOf(requestId)).state === 'queued') if ((await dispatchSharedOnce(pool, adapter())).state === 'idle') throw Error('the dispatcher does not pick the job')
    return jobOf(requestId)
  }

  // First: the other parts leave jobs a worker would run before these.
  describe('the build', () => {
    const activate = async () => {
      const failures: unknown[] = []
      await reconcileOdooOnboardings(pool, config, adapter(), (_message, error) => { failures.push(error) })
      expect(failures).toEqual([])
    }

    it('sends the stored payload with every observation and the apply, reports what was skipped, and clears the payload when the workspace is active', async () => {
      const { requestId } = await reserve()
      await publish(requestId)
      expect(await foundingSkippedOf(pool, requestId)).toBeNull()
      expect((await build(requestId)).state).toBe('verified')
      const mine = gate.requests.filter(request => request.job.requestId === requestId)
      expect(new Set(mine.map(request => request.action))).toEqual(new Set(['observe', 'apply']))
      for (const request of mine) expect(request.founding).toEqual(PAYLOAD)
      expect(await foundingSkippedOf(pool, requestId)).toEqual(['logo'])
      expect((await onboarding(requestId)).founding).toEqual(PAYLOAD)
      await activate()
      expect(await onboarding(requestId)).toMatchObject({ stage: 'active', founding: null, founding_sha256: foundingDigest(PAYLOAD) })
      expect(await foundedStageOf(pool, requestId)).toBe('active')
      expect((await pool.query('SELECT t.status,b.enabled FROM tenants t JOIN shared_registry_bindings b ON b.control_tenant_id=t.id WHERE t.id=$1', [requestId])).rows).toEqual([{ status: 'active', enabled: true }])
    })

    it('completes a subscription that is suspended while it runs', async () => {
      const founded = await reserve()
      await publish(founded.requestId)
      gate.during = async () => { await setStatus(founded, 'suspended') }
      expect((await build(founded.requestId)).state).toBe('verified')
      gate.during = async () => {}
      await activate()
      expect(await onboarding(founded.requestId)).toMatchObject({ stage: 'active', founding: null })
    })

    it('is verified by observation after a quarantine behind a finished effect: the payload is still there, and goes with the activation', async () => {
      const { requestId } = await reserve()
      await publish(requestId)
      gate.dies = true
      await expect(build(requestId)).rejects.toThrow('shared_effect_unverified')
      const job = await jobOf(requestId)
      expect(job.state).toBe('needs_intervention')
      expect(await foundedStageOf(pool, requestId)).toBe('needs_intervention')
      expect((await onboarding(requestId)).founding).toEqual(PAYLOAD)
      gate.requests = []
      expect((await recoverSharedJob(pool, job.id, hostOperatorActor(), 'The effect had finished', adapter())).state).toBe('verified')
      expect(gate.requests.map(request => request.action)).toEqual(['observe', 'observe'])
      expect(await foundingSkippedOf(pool, requestId)).toEqual(['logo'])
      await activate()
      expect(await onboarding(requestId)).toMatchObject({ stage: 'active', founding: null, founding_sha256: foundingDigest(PAYLOAD) })
    })
  })

  describe('the reservation', () => {
    it('freezes the payload and its digest, and publishes and queues nothing', async () => {
      const { requestId } = await reserve()
      expect(await onboarding(requestId)).toEqual({ stage: 'reserved', job_id: null, founding: PAYLOAD, founding_sha256: foundingDigest(PAYLOAD), error_code: null })
      expect(await counts(requestId)).toEqual({ tenants: 1, onboardings: 1, bindings: 0, jobs: 0 })
      expect(await transaction(pool, client => foundedStageOf(client, requestId))).toBe('reserved')
    })

    it('belongs to the caller: a failure after it leaves nothing', async () => {
      const requestId = randomUUID()
      await expect(transaction(pool, async client => { await reserveOn(client, requestId); throw Error('the caller failed') })).rejects.toThrow('the caller failed')
      expect(await counts(requestId)).toEqual({ tenants: 0, onboardings: 0, bindings: 0, jobs: 0 })
      expect((await pool.query('SELECT 1 FROM workspace_slugs WHERE slug=$1', [generatedWorkspaceSlug(requestId)])).rowCount).toBe(0)
    })

    it('gives two concurrent calls for one request one row and the same answer', async () => {
      const requestId = randomUUID()
      const answers = await Promise.all([1, 2].map(() => transaction(pool, client => reserveOn(client, requestId))))
      expect(answers.map(({ tenantId, host }) => ({ tenantId, host }))).toEqual(Array(2).fill({ tenantId: requestId, host: `${generatedWorkspaceSlug(requestId)}.founded.test` }))
      expect(answers.map(answer => answer.replay).sort()).toEqual([false, true])
      expect(await counts(requestId)).toMatchObject({ tenants: 1, onboardings: 1 })
    })

    it('refuses the same request with another payload or with none, and a payload the gate would refuse, without naming a value', async () => {
      const { requestId } = await reserve()
      const again = (founding?: FoundingPayload) => transaction(pool, client => reserveOnboarding(client, { runtime: loadSharedRuntimeConfig(config.sharedRuntimeConfigPath!), actor: actorOf(requestId), input: inputOf(requestId), founding }))
      await expect(again({ supportAccount: PAYLOAD.supportAccount })).rejects.toThrow('idempotency_conflict')
      await expect(again()).rejects.toThrow('idempotency_conflict')
      const refused = await again({ ...PAYLOAD, profile: { city: 'secret-city\n' } }).catch((error: unknown) => error)
      expect(refused).toBeInstanceOf(Error)
      expect(JSON.stringify(refused) + String(refused)).not.toContain('secret-city')
      expect((await onboarding(requestId)).founding).toEqual(PAYLOAD)
    })
  })

  describe('the publication', () => {
    it('queues one job that carries the digest, and answers the same when it runs again', async () => {
      const { requestId } = await reserve()
      const first = await publish(requestId)
      expect(first).toMatchObject({ tenant_id: requestId, status: 'provisioning' })
      expect(await publish(requestId)).toEqual(first)
      expect(await counts(requestId)).toEqual({ tenants: 1, onboardings: 1, bindings: 1, jobs: 1 })
      expect(await jobOf(requestId)).toMatchObject({ id: first.job_id, reason: inputOf(requestId).reason, payload: { foundingSha256: foundingDigest(PAYLOAD) } })
      expect(JSON.stringify((await jobOf(requestId)).payload)).not.toContain(PAYLOAD.supportAccount.login)
      expect(await transaction(pool, client => foundedStageOf(client, requestId))).toBe('queued')
    })

    it('refuses a request that was never reserved', async () => {
      await expect(publish(randomUUID())).rejects.toThrow('shared_onboarding_missing')
    })

    /** A process that stops before its statement number `statements`: from then on nothing reaches the database, no rollback either. */
    function stoppingPool(statements: number) {
      let left = statements
      const state = { stopped: false }
      const alive = () => { if (state.stopped || left-- === 0) { state.stopped = true; throw Error('process_stopped') } }
      const on = { query: async (...args: Parameters<Pool['query']>) => { alive(); return pool.query(...args) }, connect: async () => {
        alive()
        const client = await pool.connect()
        return { query: async (...args: Parameters<PoolClient['query']>) => { alive(); return client.query(...args) }, release: (broken?: boolean) => client.release(state.stopped || broken) }
      } }
      return { on: on as unknown as Pool, state }
    }

    it('ends with one binding and one job after a stop before any of its statements and a second call', async () => {
      let stops = 0
      for (;; stops++) {
        const { requestId } = await reserve()
        const { on, state } = stoppingPool(stops)
        const outcome = await publish(requestId, on).then(() => 'finished', (error: Error) => error.message)
        if (!state.stopped) { expect(outcome).toBe('finished'); break }
        expect(outcome).toBe('process_stopped')
        const resumed = await publish(requestId)
        expect(resumed.job_id, `stop ${stops}`).not.toBeNull()
        expect(await counts(requestId), `stop ${stops}`).toEqual({ tenants: 1, onboardings: 1, bindings: 1, jobs: 1 })
        expect(existsSync(`${config.tenantRegistryPath}.pending`), `stop ${stops}`).toBe(false)
      }
      expect(stops).toBeGreaterThan(30)
      const file = JSON.parse(await readFile(config.tenantRegistryPath!, 'utf8'))
      expect(file.snapshotRevision).toBe((await pool.query('SELECT revision::int AS revision FROM shared_registry_state')).rows[0].revision)
    }, 120_000)
  })

  describe('the authority', () => {
    const holds = (requestId: string, actor = actorOf(requestId)) => transaction(pool, client => requireOnboardingAuthority(client, actor)).then(() => true, (error: Error) => error.message)
    const jobHolds = async (requestId: string) => Boolean((await pool.query(`SELECT 1 FROM shared_jobs queued WHERE queued.control_tenant_id=$1 AND (${commercialProvisionAuthoritySql()})`, [requestId])).rowCount)

    it('holds whatever the status of the subscription', async () => {
      const founded = await reserve()
      await publish(founded.requestId)
      for (const status of ['founding', 'active', 'suspended', 'ended']) {
        await setStatus(founded, status)
        expect([await holds(founded.requestId), await jobHolds(founded.requestId)], status).toEqual([true, true])
      }
    })

    it.each<[string, (founded: Founded) => Promise<unknown>]>([
      ['is being deleted', ({ customerId }) => retire(customerId)],
      ['is fed by another source', ({ requestId }) => transaction(pool, async client => { await declareWriter(client, 'switch'); await client.query("UPDATE entitlement_state SET source='manual' WHERE control_tenant_id=$1", [requestId]) })],
      ['is not bound to a subscription', ({ subscriptionId }) => pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=NULL,bound_at=NULL WHERE subscription_id=$1', [subscriptionId])],
      ['belongs to a customer of another request', ({ customerId }) => pool.query('UPDATE customers SET enrollment_request_id=NULL WHERE id=$1', [customerId])],
    ])('is refused for a workspace that %s', async (_name, change) => {
      const founded = await reserve()
      await publish(founded.requestId)
      await change(founded)
      expect([await holds(founded.requestId), await jobHolds(founded.requestId)]).toEqual(['commercial_enrollment_forbidden', false])
    })

    it('is not given to the actor of another request, nor before the workspace is bound', async () => {
      const mine = await reserve(), other = await reserve()
      await expect(publishOnboarding(pool, config, actorOf(other.requestId), mine.requestId)).resolves.toMatchObject({ job_id: null })
      expect(await counts(mine.requestId)).toMatchObject({ bindings: 0, jobs: 0 })
      const requestId = randomUUID()
      await transaction(pool, client => reserveOn(client, requestId))
      expect(await holds(requestId)).toBe('commercial_enrollment_forbidden')
    })

    it('waits for the subscription before it holds the customer, so a pack credit can go on to the customer', async () => {
      const founded = await reserve()
      const client = await pool.connect()
      try {
        await client.query('BEGIN')
        await client.query('SELECT 1 FROM billing_source_subscriptions WHERE subscription_id=$1 FOR UPDATE', [founded.subscriptionId])
        const check = holds(founded.requestId)
        await vi.waitFor(async () => { expect((await pool.query("SELECT 1 FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'")).rowCount).toBe(1) }, { timeout: 5_000 })
        await client.query('SELECT 1 FROM customers WHERE id=$1 FOR UPDATE NOWAIT', [founded.customerId])
        await client.query('COMMIT')
        expect(await check).toBe(true)
      } finally { client.release(true) }
    })

    it('never deadlocks with pack credits while the heartbeat repeats it', async () => {
      const founded = await reserve()
      const ctx = { mapping: MAPPING, now: () => new Date() }
      const firstInvoice = Date.now() * 1000
      let running = true
      const beats = Promise.all([1, 2, 3].map(async () => { let beaten = 0; while (running) { expect(await holds(founded.requestId)).toBe(true); beaten++ } return beaten }))
      try {
        for (let round = 0; round < 150; round++) await Promise.all([
          transaction(pool, client => recordPaidInvoice(client, { invoice_id: firstInvoice + round, customer_external_ref: founded.customerRef, lines: [{ product_code: 'AI-CREDIT-100', quantity: 1 }] }, ctx)),
          transaction(pool, client => resolveHeldCredits(client, founded.customerRef, ctx)),
        ])
      } finally { running = false }
      expect(Math.min(...await beats)).toBeGreaterThan(10)
      expect((await pool.query("SELECT count(*)::int AS n FROM billing_source_pack_credits WHERE control_tenant_id=$1 AND state='credited'", [founded.requestId])).rows[0].n).toBe(150)
    }, 60_000)
  })
})
