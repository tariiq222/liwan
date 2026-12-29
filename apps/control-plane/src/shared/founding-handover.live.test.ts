import { randomUUID } from 'node:crypto'
import { mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { setup, url } from '../__tests__/commercial-helpers.js'
import { createRelease } from '../commercial/catalog-releases.js'
import { foundingRetryFixture } from '../billing-source/__tests__/founding-retry-support.js'
import { NO_PRODUCTS } from '../billing-source/__tests__/support.js'
import { processFoundingClosures } from '../billing-source/founding-closure.js'
import { readFoundingExecution, type FoundingExecutionProof } from '../billing-source/founding-execution.js'
import { foundingExecutionRequestSchema, type FoundingExecutionReply, type FoundingExecutionRequest } from '../billing-source/founding-execution-wire.js'
import { requestFoundingRetry } from '../billing-source/founding-retry.js'
import { runSharedJob } from './job-worker.js'
import { reconcileOdooOnboardings } from './odoo-adapter.js'
import { publishRegistryMutation, readCompletedRegistry } from './registry-store.js'
import { commercialEnrollmentActor } from './commercial-enrollment-authority.js'

type TenantFixture = Awaited<ReturnType<Awaited<ReturnType<typeof foundingRetryFixture>>['create']>>
type ReplyHook = (request: FoundingExecutionRequest, reply: FoundingExecutionReply) => Promise<void>

const suite = url ? describe : describe.skip
suite('the actual founding worker hands over only a confirmed generation and closes uncertain generations', () => {
  let pool: Pool, fixture: Awaited<ReturnType<typeof foundingRetryFixture>>, database: string

  // Every case gets its own database: held attempts from one case must never be cleaned up by another case's fixture.
  beforeEach(async () => {
    database = `liwan_control_scratch_fhandover${randomUUID().replaceAll('-', '').slice(0, 8)}`
    const adminUrl = new URL(url!); adminUrl.pathname = '/postgres'
    const admin = new Pool({ connectionString: adminUrl.toString() })
    try { await admin.query(`CREATE DATABASE ${database}`) } finally { await admin.end() }
    const dsn = new URL(url!); dsn.pathname = `/${database}`
    pool = new Pool({ connectionString: dsn.toString(), max: 8 })
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'founding-handover', actorUid: 7 },
      { catalog_version: version, reason: 'Isolated founding handover acceptance' }, NO_PRODUCTS)
    fixture = await foundingRetryFixture(pool)
  })
  afterEach(async () => {
    await fixture?.close(); await pool?.end()
    if (!database) return
    const dsn = new URL(url!); dsn.pathname = '/postgres'
    const admin = new Pool({ connectionString: dsn.toString() })
    try { await admin.query(`DROP DATABASE ${database} WITH (FORCE)`) } finally { await admin.end() }
  })

  async function tenant() {
    const f = await fixture.create(null, { preserveExisting: true, original: true })
    expect((await pool.query('SELECT state,attempt_id,fence FROM shared_jobs WHERE id=$1', [f.jobId])).rows[0])
      .toEqual({ state: 'queued', attempt_id: null, fence: '0' })
    const source = f.adapter.foundingExecution!, apply = f.adapter.applyFenced
    const calls: FoundingExecutionRequest[] = []
    const stoppedPath = join(f.root, `stopped-${f.jobId}.json`)
    const faults: { afterReply?: ReplyHook; beforeHostReceipt?: () => Promise<void> } = {}
    let sourceReply: FoundingExecutionReply | undefined, writes = 0
    f.adapter.foundingExecution = async raw => {
      const request = foundingExecutionRequestSchema.parse(raw)
      calls.push(structuredClone(request))
      const reply = structuredClone(await source(request))
      sourceReply = reply
      await faults.afterReply?.(request, reply)
      return reply
    }
    f.adapter.applyFenced = async input => {
      if (await readFile(stoppedPath).then(() => true, error => {
        if (error.code === 'ENOENT') return false
        throw error
      })) throw Error('synthetic_host_already_stopped')
      const execution = await readFoundingExecution(pool, f.jobId)
      if (!input.foundingExecution || execution?.state !== 'consumed'
        || JSON.stringify(input.foundingExecution) !== JSON.stringify({ binding: execution.binding, grant: execution.grant })) {
        throw Error('synthetic_host_requires_exact_consumed_generation')
      }
      await apply(input)
      writes++
    }
    f.adapter.closeFounding = async proof => {
      // This synthetic host boundary persists an immutable stopped receipt; the real closure worker must prove file denial first.
      const execution = await readFoundingExecution(pool, f.jobId)
      const snapshot = await readCompletedRegistry(f.config.tenantRegistryPath!)
      const binding = (await pool.query('SELECT enabled FROM shared_registry_bindings WHERE control_tenant_id=$1', [f.tenantId])).rows[0]
      if (execution?.state !== 'closing' || !execution.grant || binding?.enabled
        || JSON.stringify(proof) !== JSON.stringify({ binding: execution.binding, grant: execution.grant })
        || !snapshot?.targets.some(target => target.host === proof.binding.host && !target.enabled
          && target.database === proof.binding.database && target.filestore === proof.binding.filestore)) {
        throw Error('synthetic_host_requires_exact_disabled_readback')
      }
      let receipt: { closed: true; receipt_id: string; foundingExecution: FoundingExecutionProof }
      try {
        receipt = JSON.parse(await readFile(stoppedPath, 'utf8'))
        if (JSON.stringify(receipt.foundingExecution) !== JSON.stringify(proof)) throw Error('synthetic_host_stop_identity_changed')
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error
        receipt = { closed: true, receipt_id: randomUUID(), foundingExecution: structuredClone(proof) }
        await writeFile(stoppedPath, JSON.stringify(receipt), { flag: 'wx' })
      }
      await faults.beforeHostReceipt?.()
      return receipt
    }
    return { ...f, calls, faults, stoppedPath, sourceReply: () => sourceReply, writes: () => writes }
  }
  type Tenant = Awaited<ReturnType<typeof tenant>>
  const log: (message: string, error?: unknown) => void = () => {}
  const reconcile = (f: TenantFixture) => reconcileOdooOnboardings(pool, f.config, f.adapter, log)
  const close = (f: TenantFixture) => processFoundingClosures(pool, f.config, f.adapter, { log })
  async function rows(f: TenantFixture) {
    return (await pool.query(`SELECT j.state AS job_state,j.attempt_id,j.fence::float8 AS fence,j.receipt,
      o.stage,o.founding,o.founding_sha256,t.status,b.enabled,b.registry_revision::float8 AS registry_revision,
      e.state AS execution_state,e.execution_id,e.closure_receipt_id
      FROM shared_jobs j JOIN shared_onboardings o ON o.job_id=j.id JOIN tenants t ON t.id=o.control_tenant_id
      JOIN shared_registry_bindings b ON b.control_tenant_id=t.id
      LEFT JOIN billing_source_founding_executions e ON e.job_id=j.id WHERE j.id=$1`, [f.jobId])).rows[0]
  }
  async function effects(f: TenantFixture) {
    return (await pool.query('SELECT business_key,payload_digest,attempt_id,fence::float8 AS fence FROM shared_effects WHERE tenant_id=$1', [f.payload.binding.tenantId])).rows
  }
  async function route(f: TenantFixture) {
    return (await readCompletedRegistry(f.config.tenantRegistryPath!))?.targets.find(target => target.tenantId === f.payload.binding.tenantId)
  }
  async function ready(f: Tenant) {
    expect(await rows(f)).toMatchObject({ job_state: 'verified', stage: 'active', status: 'active', enabled: true, execution_state: 'confirmed', founding: null })
    expect((await rows(f)).founding_sha256).toBe(f.payload.foundingSha256)
    expect(await route(f)).toEqual({ ...f.payload.binding, host: (await readFoundingExecution(pool, f.jobId))!.binding.host,
      enabled: true, retired: false, registryRevision: f.payload.binding.registryRevision + 1 })
    expect(f.sourceReply()).toMatchObject({ ok: true, state: 'confirmed' })
    expect(f.writes()).toBe(1)
    expect(await effects(f)).toHaveLength(1)
  }
  async function healthy() {
    const f = await tenant()
    expect(await runSharedJob(pool, f.jobId, f.adapter)).toMatchObject({ state: 'verified' })
    await reconcile(f); await ready(f)
    return { f, route: await route(f), effects: await effects(f), row: await rows(f), calls: f.calls.length }
  }
  async function unaffected(h: Awaited<ReturnType<typeof healthy>>) {
    expect(await route(h.f)).toEqual(h.route)
    expect(await effects(h.f)).toEqual(h.effects)
    expect(await rows(h.f)).toEqual(h.row)
    expect(h.f.calls).toHaveLength(h.calls)
  }
  async function closed(f: Tenant, effectCount: number) {
    expect(await rows(f)).toMatchObject({ enabled: false, status: 'needs_intervention', execution_state: 'closed' })
    expect(await route(f)).toMatchObject({ enabled: false, database: f.payload.binding.database, filestore: f.payload.binding.filestore })
    const receipt = JSON.parse(await readFile(f.stoppedPath, 'utf8'))
    expect((await rows(f)).closure_receipt_id).toBe(receipt.receipt_id)
    expect(f.sourceReply()).toMatchObject({ ok: true, state: 'closed' })
    expect(await effects(f)).toHaveLength(effectCount)
    return receipt
  }
  async function refusesRevival(f: Tenant, retryRefusal: 'founding_execution_attempt_exists' | 'founding_retry_onboarding_unavailable' = 'founding_execution_attempt_exists') {
    const before = await rows(f), beforeEffects = await effects(f), beforeCalls = f.calls.length
    await expect(runSharedJob(pool, f.jobId, f.adapter)).rejects.toThrow('shared_job_not_claimable')
    await expect(requestFoundingRetry(pool, f.config, { subscriptionId: f.id, actor: f.actor, operator: 'cli:handover',
      reason: 'Late retry must not replace the exact execution', dryRun: false })).rejects.toThrow(retryRefusal)
    const snapshot = await readCompletedRegistry(f.config.tenantRegistryPath!)
    await expect(publishRegistryMutation(pool, f.config.tenantRegistryPath!, commercialEnrollmentActor(f.config, f.tenantId), {
      controlTenantId: f.tenantId, expectedSnapshotRevision: snapshot!.snapshotRevision,
      target: { ...f.payload.binding, host: (await readFoundingExecution(pool, f.jobId))!.binding.host,
        enabled: true, registryRevision: before.registry_revision + 1 }, reason: 'Generic publication cannot revive a closed generation',
    })).rejects.toThrow('founding_execution_closing')
    expect(await rows(f)).toEqual(before)
    expect(await effects(f)).toEqual(beforeEffects)
    expect(f.calls).toHaveLength(beforeCalls)
  }

  // Removing the final source confirmation or enabling before delivered must break this full-path assertion.
  it('runs the real worker, publisher, readback and final source confirmation exactly once', async () => {
    const f = await tenant()
    f.faults.afterReply = async request => {
      const current = await rows(f)
      if (request.action === 'issue') expect(current).toMatchObject({ execution_state: 'issuing', enabled: false })
      if (request.action === 'consume') expect(current).toMatchObject({ execution_state: 'issued', enabled: false })
      if (request.action === 'publish') expect(current).toMatchObject({ job_state: 'verified', execution_state: 'consumed', enabled: false })
      if (request.action === 'deliver') {
        expect(current).toMatchObject({ job_state: 'verified', execution_state: 'publishing', enabled: false })
        expect(await route(f)).toMatchObject({ enabled: false })
      }
      if (request.action === 'confirm') {
        expect(current).toMatchObject({ job_state: 'verified', execution_state: 'delivered', stage: 'active', status: 'active', enabled: true, founding: null })
        expect(await route(f)).toMatchObject({ enabled: true, database: request.binding.database,
          filestore: request.binding.filestore, host: request.binding.host, registryRevision: f.payload.binding.registryRevision + 1 })
      }
    }
    expect(await runSharedJob(pool, f.jobId, f.adapter)).toMatchObject({ state: 'verified' })
    expect(await rows(f)).toMatchObject({ job_state: 'verified', execution_state: 'consumed', enabled: false })
    await reconcile(f); await ready(f)
    expect(f.calls.map(call => call.action)).toEqual(['issue', 'consume', 'publish', 'deliver', 'status', 'confirm'])
    const snapshot = await readFile(f.config.tenantRegistryPath!, 'utf8'), calls = f.calls.length, evidence = await effects(f)
    await reconcile(f); await close(f)
    expect(await readFile(f.config.tenantRegistryPath!, 'utf8')).toBe(snapshot)
    expect(f.calls).toHaveLength(calls)
    expect(await effects(f)).toEqual(evidence)
  })

  // Reissuing under a new attempt or accepting an uncertain issue as admission must break the zero-effect check.
  it('recovers a lost issue only for physical closure and refuses generic and late revival', async () => {
    const h = await healthy(), f = await tenant()
    f.faults.afterReply = async request => { if (request.action === 'issue') throw Error('synthetic_issue_response_lost') }
    await expect(runSharedJob(pool, f.jobId, f.adapter)).rejects.toThrow('synthetic_issue_response_lost')
    expect(await readFoundingExecution(pool, f.jobId)).toMatchObject({ state: 'closing', grant: null })
    expect(f.writes()).toBe(0)
    f.faults.afterReply = undefined
    await close(f); await closed(f, 0)
    expect(f.calls.filter(call => call.action === 'issue').map(call => call.binding)).toEqual([f.calls[0]!.binding, f.calls[0]!.binding])
    expect(f.calls.some(call => ['consume', 'publish', 'deliver', 'confirm'].includes(call.action))).toBe(false)
    await refusesRevival(f); await unaffected(h)
  })

  // Treating a timed-out delivered response as a route permit must break disabled file readback and the retained generation.
  it('closes an accepted delivery whose response was lost without applying or enabling again', async () => {
    const h = await healthy(), f = await tenant()
    await runSharedJob(pool, f.jobId, f.adapter)
    const evidence = await effects(f)
    f.faults.afterReply = async request => { if (request.action === 'deliver') throw Error('synthetic_delivery_response_lost') }
    await reconcile(f)
    expect(await rows(f)).toMatchObject({ enabled: false, execution_state: 'closing', status: 'needs_intervention' })
    expect(f.sourceReply()).toMatchObject({ ok: true, state: 'delivered' })
    f.faults.afterReply = undefined
    await close(f); await closed(f, 1)
    expect(await effects(f)).toEqual(evidence)
    expect(f.writes()).toBe(1)
    expect(f.calls.filter(call => call.action === 'issue')).toHaveLength(1)
    await refusesRevival(f); await unaffected(h)
  })

  // Rechecking the expired local deadline before exact confirmed-source status would incorrectly destroy a settled service.
  it('recovers a lost successful final acknowledgment after the original cutoff without a second effect', async () => {
    const h = await healthy(), f = await tenant()
    f.sourceState.deadline = new Date(Date.now() + 5000)
    f.faults.afterReply = async (request, reply) => {
      if (request.action !== 'confirm' || !reply.ok) return
      await new Promise(resolve => setTimeout(resolve, Math.max(0, Date.parse(reply.grant.deadline_at!) - Date.now()) + 30))
      throw Error('synthetic_confirm_response_lost')
    }
    await runSharedJob(pool, f.jobId, f.adapter)
    await reconcile(f); await ready(f)
    expect(f.calls.map(call => call.action)).toEqual(['issue', 'consume', 'publish', 'deliver', 'status', 'confirm', 'status'])
    await close(f); await ready(f); await unaffected(h)
  }, 15_000)

  // Allowing fresh publication after the source-owned cutoff must break this withheld route and exact-generation closure.
  it('expires a verified physical generation before publication and closes it while preserving the healthy tenant', async () => {
    const h = await healthy(), f = await tenant()
    f.sourceState.deadline = new Date(Date.now() + 5000)
    await runSharedJob(pool, f.jobId, f.adapter)
    const execution = (await readFoundingExecution(pool, f.jobId))!, evidence = await effects(f)
    await new Promise(resolve => setTimeout(resolve, Math.max(0, Date.parse(execution.grant!.deadline_at!) - Date.now()) + 30))
    await reconcile(f)
    expect(await rows(f)).toMatchObject({ enabled: false, execution_state: 'closing', status: 'needs_intervention' })
    expect(f.calls.map(call => call.action)).toEqual(['issue', 'consume'])
    await close(f); await closed(f, 1)
    expect(await effects(f)).toEqual(evidence)
    await refusesRevival(f); await unaffected(h)
  }, 15_000)

  // Clearing the pending barrier after a failed rename or closing the source without file denial must break this case.
  it('holds after a real registry-file write failure, then publishes denial before host and source closure', async () => {
    const h = await healthy(), f = await tenant(), path = f.config.tenantRegistryPath!, saved = `${path}.before-fault`
    await runSharedJob(pool, f.jobId, f.adapter)
    const evidence = await effects(f)
    await rename(path, saved); await mkdir(path)
    try {
      await reconcile(f)
      expect(await readCompletedRegistry(path)).toBeNull()
      expect(JSON.parse(await readFile(`${path}.pending`, 'utf8'))).toMatchObject({ sourceConfirmationRequired: true })
      expect(await rows(f)).toMatchObject({ execution_state: 'closing', status: 'needs_intervention' })
      await close(f)
      expect(await readFoundingExecution(pool, f.jobId)).toMatchObject({ state: 'closing' })
      await expect(readFile(f.stoppedPath)).rejects.toMatchObject({ code: 'ENOENT' })
      expect(f.calls.some(call => call.action === 'close')).toBe(false)
    } finally {
      await rm(path, { recursive: true }); await rename(saved, path)
    }
    await close(f); await closed(f, 1)
    await expect(readFile(`${path}.pending`)).rejects.toMatchObject({ code: 'ENOENT' })
    expect(await effects(f)).toEqual(evidence)
    await unaffected(h)
  }, 15_000) // Real PG plus fsynced publication and two closure passes exceeded 5s in the combined scratch run.

  // Changing the stopped receipt on replay or treating a lost close acknowledgment as completed must break this durable replay.
  it('replays a crash after source close with the same stopped receipt and no replacement generation', async () => {
    const h = await healthy(), f = await tenant()
    await runSharedJob(pool, f.jobId, f.adapter)
    f.faults.afterReply = async request => { if (request.action === 'deliver') throw Error('synthetic_delivery_response_lost') }
    await reconcile(f)
    f.faults.afterReply = async request => { if (request.action === 'close') throw Error('synthetic_close_response_lost') }
    await close(f)
    expect(await rows(f)).toMatchObject({ execution_state: 'closing', enabled: false })
    expect(f.sourceReply()).toMatchObject({ ok: true, state: 'closed' })
    const stopped = await readFile(f.stoppedPath, 'utf8'), receipt = JSON.parse(stopped), evidence = await effects(f)
    expect((await rows(f)).closure_receipt_id).toBe(receipt.receipt_id)
    f.faults.afterReply = undefined
    await close(f); await closed(f, 1)
    expect(await readFile(f.stoppedPath, 'utf8')).toBe(stopped)
    const requests = f.calls.filter(call => call.action === 'close')
    expect(requests).toHaveLength(2)
    expect(requests[1]).toEqual(requests[0])
    const snapshot = await readFile(f.config.tenantRegistryPath!, 'utf8'), calls = f.calls.length
    await close(f)
    expect(f.calls).toHaveLength(calls)
    expect(await readFile(f.config.tenantRegistryPath!, 'utf8')).toBe(snapshot)
    expect(await effects(f)).toEqual(evidence)
    await unaffected(h)
  })

  // A source-confirmed flag with lost independent readback cannot substitute for usable publication authority or authorize another effect.
  it('holds an ambiguous final acknowledgment and never reconstructs authority from local active state', async () => {
    const h = await healthy(), f = await tenant()
    let confirmed = false
    f.faults.afterReply = async (request, reply) => {
      if (request.action === 'confirm') { confirmed = true; throw Error('synthetic_confirm_response_lost') }
      if (request.action === 'status' && confirmed && reply.ok) throw Error('synthetic_status_unavailable')
    }
    await runSharedJob(pool, f.jobId, f.adapter)
    await reconcile(f)
    expect(await rows(f)).toMatchObject({ execution_state: 'closing', enabled: false, status: 'needs_intervention' })
    expect(await route(f)).toMatchObject({ enabled: false })
    const evidence = await effects(f)
    f.faults.afterReply = undefined
    await close(f); await reconcile(f)
    expect(await readFoundingExecution(pool, f.jobId)).toMatchObject({ state: 'confirmed_held' })
    expect(f.calls.some(call => call.action === 'close' || call.action === 'abort')).toBe(false)
    expect(await route(f)).toMatchObject({ enabled: false })
    const audit = (await pool.query("SELECT metadata FROM audit_events WHERE action='billing_source.founding_confirmation_reconciled' AND subject=$1", [f.jobId])).rows
    expect(audit).toEqual([{ metadata: { binding: (await readFoundingExecution(pool, f.jobId))!.binding,
      grant: (await readFoundingExecution(pool, f.jobId))!.grant, sourceState: 'confirmed', routeDisabled: true, outcome: 'confirmed_held' } }])
    const calls = f.calls.length
    await close(f); await reconcile(f)
    expect(f.calls).toHaveLength(calls)
    await refusesRevival(f, 'founding_retry_onboarding_unavailable')
    expect(await effects(f)).toEqual(evidence)
    expect(f.writes()).toBe(1)
    await unaffected(h)
  })

  // A rollback after source success must reconcile its exact accepted generation, never abort success or rerun apply.
  it('reconciles source confirmation after the local settlement transaction rolls back while preserving healthy publication', async () => {
    const h = await healthy(), f = await tenant()
    f.faults.afterReply = async request => {
      if (request.action !== 'confirm') return
      await pool.query(`CREATE FUNCTION reject_founding_confirmation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN IF NEW.job_id='${f.jobId}'::uuid AND NEW.state='confirmed' THEN RAISE EXCEPTION 'synthetic_confirmation_settlement_rollback'; END IF; RETURN NEW; END; $$`)
      await pool.query(`CREATE TRIGGER reject_founding_confirmation BEFORE UPDATE ON billing_source_founding_executions
        FOR EACH ROW EXECUTE FUNCTION reject_founding_confirmation()`)
    }
    await runSharedJob(pool, f.jobId, f.adapter)
    const evidence = await effects(f)
    await reconcile(f)
    expect(await rows(f)).toMatchObject({ execution_state: 'closing', enabled: false, status: 'needs_intervention' })
    expect(f.sourceReply()).toMatchObject({ ok: true, state: 'confirmed' })
    await expect(readFile(`${f.config.tenantRegistryPath}.pending`)).rejects.toMatchObject({ code: 'ENOENT' })
    await unaffected(h)
    f.faults.afterReply = undefined
    await close(f)
    expect(await rows(f)).toMatchObject({ execution_state: 'confirmed_held', enabled: false, status: 'needs_intervention' })
    expect(f.calls.filter(call => call.action === 'confirm')).toHaveLength(1)
    expect(f.calls.some(call => call.action === 'abort' || call.action === 'close')).toBe(false)
    expect(await effects(f)).toEqual(evidence)
    expect(f.writes()).toBe(1)
    expect((await pool.query("SELECT 1 FROM audit_events WHERE action='billing_source.founding_confirmation_reconciled' AND subject=$1", [f.jobId])).rowCount).toBe(1)
    await refusesRevival(f, 'founding_retry_onboarding_unavailable'); await unaffected(h)
  })

  // A failure after committed local confirmation cannot leave the shared reader barrier blocking every tenant.
  it('republishes healthy registry after local confirmed settlement succeeds but final confirmation readback fails', async () => {
    const h = await healthy(), f = await tenant()
    let injected = false, confirmedCommit = false
    // A one-shot client fault leaves all subsequent recovery SQL usable, including safe snapshot republishing.
    const connect = pool.connect.bind(pool)
    pool.connect = ((callback?: Parameters<typeof pool.connect>[0]) => {
      if (typeof callback === 'function') return connect(callback)
      return connect().then(client => {
      const clientQuery = client.query.bind(client)
      let confirmedUpdate = false
      client.query = (async (...args: any[]) => {
        const result = await (clientQuery as any)(...args)
        if (typeof args[0] === 'string' && args[0].startsWith('UPDATE billing_source_founding_executions SET execution_id=') && args[1]?.[4] === 'confirmed') confirmedUpdate = true
        if (args[0] === 'COMMIT' && confirmedUpdate) confirmedCommit = true
        if (!injected && confirmedCommit && typeof args[0] === 'string' && args[0] === 'SELECT * FROM billing_source_founding_executions WHERE job_id=$1 FOR UPDATE'
          && result.rows[0]?.job_id === f.jobId && result.rows[0]?.state === 'confirmed') {
          injected = true
          throw Error('synthetic_post_settlement_readback_failed')
        }
        return result
      }) as typeof client.query
      const release = client.release.bind(client)
      client.release = (...args: Parameters<typeof client.release>) => { client.query = clientQuery; client.release = release; return release(...args) }
      return client
      })
    }) as typeof pool.connect
    try {
      await runSharedJob(pool, f.jobId, f.adapter)
      await reconcile(f)
    } finally { pool.connect = connect }
    expect(injected).toBe(true)
    expect(await rows(f)).toMatchObject({ execution_state: 'confirmed', enabled: true, stage: 'active', status: 'active' })
    expect(await route(f)).toMatchObject({ enabled: true })
    await expect(readFile(`${f.config.tenantRegistryPath}.pending`)).rejects.toMatchObject({ code: 'ENOENT' })
    expect(f.calls.filter(call => call.action === 'confirm')).toHaveLength(1)
    expect(f.calls.some(call => call.action === 'abort' || call.action === 'close')).toBe(false)
    expect(f.writes()).toBe(1)
    await unaffected(h)
  })

})
