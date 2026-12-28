import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import type { SharedJob } from '@liwan/commercial-contracts/shared'
import { transaction } from '../db.js'
import { businessKey, payloadDigest } from '../shared/provisioning.js'
import { runSharedJob, type SharedFencedAdapter } from '../shared/job-worker.js'
import { dispatchSharedOnce } from '../shared/job-dispatcher.js'
import { pushCommercialExpiry } from '../commercial/expiry-push.js'
import { resolveCommercialOdooRestore } from '../shared/odoo-backup.js'
import type { SharedRuntimeConfig } from '../shared/runtime-config.js'
import { commercialRestoreGate, readCommercialRestoreSnapshot, revalidateCommercialRestorePublication } from '../shared/shared-backup.js'
import type { ObserveRunner } from '../shared/subscription-reconcile.js'
import { url, setup, client as commercialClient } from './commercial-helpers.js'
import { grantPermanentEntitlement } from '../entitlements/manual.js'
import { vendorAccount, replaceRoles } from './helpers/vendor-session.js'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { declareWriter, switchSource } from '../entitlements/source.js'
import { insertRelease, markApplied } from '../entitlements/store.js'
import { writeSourceStatus } from '../entitlements/lifecycle.js'
import { setVendorSuspension } from '../entitlements/operator-status.js'
import { seedSubscription } from '../billing-source/__tests__/source-support.js'

// Real scratch control PG; physical restore/reconfigure are fake readback receipts.
// No tenant database, Docker process, registry file, or production adapter is used.
if (url) {
  const target = new URL(url)
  if (!['127.0.0.1', 'localhost', '[::1]'].includes(target.hostname) || !/^\/liwan_control_scratch_[a-z0-9]+$/.test(target.pathname)) throw Error('loopback scratch control DB required')
}
describe.skipIf(!url)('shared restore waiting for commercial reconciliation', () => {
  const pool = new Pool({ connectionString: url, max: 10 })
  const issuer = vendorActorIssuer(`restore-waiting-${randomUUID()}`)
  const fixtureTenants: string[] = []
  afterEach(async () => {
    // Failed expected regressions may leave a queued repair; isolate the next
    // dispatch case without changing/deleting its immutable receipt evidence.
    for (const tenant of fixtureTenants.splice(0)) await pool.query('UPDATE tenants SET operations_enabled=false WHERE id=$1', [tenant])
  })
  beforeAll(async () => {
    const { version } = await setup(pool)
    expect((await commercialClient(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Restore publication concurrency' })).status).toBe(201)
    await vendorAccount(pool, ['operations'], 7)
  })
  afterAll(() => pool.end())

  async function fixture(commercial: boolean) {
    const tenant = randomUUID(), backupId = randomUUID(), approval = randomUUID(), id = randomUUID()
    fixtureTenants.push(tenant)
    const slug = `t${tenant.replaceAll('-', '')}`, database = `liwan_scratch_${randomUUID().replaceAll('-', '')}`
    const restoredDatabase = `liwan_scratch_${randomUUID().replaceAll('-', '')}`
    const binding = { tenantId: slug, database, filestore: database, registryRevision: 1 }
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Waiting restore','saas','shared_managed',$2,true)", [tenant, slug])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.invalid`, database])
    await pool.query("INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by) VALUES($1,$2,$3,$4,$4,'{}',$5,$6,'fake-backup','verified',$7)", [backupId, tenant, slug, database, 'a'.repeat(64), 'b'.repeat(64), issuer])
    await pool.query("INSERT INTO shared_restore_approvals(id,backup_id,control_tenant_id,target_database,reason,expires_at) VALUES($1,$2,$3,$4,'Waiting fixture',now()+interval '1 hour')", [approval, backupId, tenant, restoredDatabase])
    const job: Extract<SharedJob, { operation: 'restore' }> = {
      schemaVersion: 1, operation: 'restore', requestId: randomUUID(), approvalId: approval, binding,
      backup: { schemaVersion: 1, backupId, binding, databaseSha256: 'a'.repeat(64), filestoreSha256: 'b'.repeat(64), consistency: 'verified' },
    }
    await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason) VALUES($1,$2,$3,$4,$5,$6,7,'Waiting fixture')", [id, tenant, businessKey(job), job, payloadDigest(job), issuer])
    const applied = randomUUID(), older = randomUUID(), order = randomUUID()
    const subscription = randomUUID()
    if (commercial) {
      const customer = randomUUID()
      await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Waiting paid customer',$2)", [customer, tenant])
      await pool.query('INSERT INTO subscriptions(id,customer_id,tenant_id) VALUES($1,$2,$3)', [subscription, customer, tenant])
      await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,2,$3,$4)', [applied, subscription, { entitlement: { modules: ['liwan_platform'], features: { 'users.limit': 10 }, digest: 'c'.repeat(64), compiler_version: 1 } }, randomUUID()])
      await pool.query("UPDATE subscriptions SET applied_revision_id=$2,state='active',revision=revision+1 WHERE id=$1", [subscription, applied])
      await pool.query("INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'change',$4,$5,'paid','applied',$6,'fixture',100,'SAR',2)", [order, customer, subscription, randomUUID(), applied, randomUUID()])
    }
    let restored = false, physicalRestores = 0
    let observed: Awaited<ReturnType<ObserveRunner>> = { commercial_revision_id: older, commercial_digest: 'b'.repeat(64), branches: [], status: 'active', commercial_valid_until: null }
    const observeSubscription = vi.fn<ObserveRunner>(async input => {
      expect(input.database).toBe(restoredDatabase)
      expect(input.tenant_id).toBe(tenant)
      expect(input).toHaveProperty('restore_id', approval)
      expect(await state()).toMatchObject({ state: 'queued', receipt: { operation: 'restore', status: 'verified' } })
      return observed
    })
    const adapter: SharedFencedAdapter = {
      observe: async () => restored ? { state: 'present', verified: true, binding, businessKey: businessKey(job), payloadDigest: payloadDigest(job) } : { state: 'absent' },
      applyFenced: async ({ assertOwned }) => { await assertOwned(); physicalRestores++; restored = true },
      observeRestoreSubscription:observeSubscription,
    }
    const state = async () => (await pool.query('SELECT state,journal,receipt,lease_until FROM shared_jobs WHERE id=$1', [id])).rows[0]
    return { id, job, tenant, approval, applied, order, subscription, restoredDatabase, adapter, observeSubscription, state,
      physicalRestores: () => physicalRestores,
      current: (expiry: string | null = null) => { observed = { commercial_revision_id: applied, commercial_digest: 'c'.repeat(64), branches: [], status: 'active', commercial_valid_until: expiry } },
    }
  }

  async function sourceFixture(source: 'manual' | 'billing_source') {
    const f = await fixture(false)
    await transaction(pool, async client => {
      await declareWriter(client, source)
      await client.query('INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,$2)', [f.tenant, source])
      await insertRelease(client, { id: f.order, tenantId: f.tenant, source, revisionId: f.applied,
        entitlement: { modules: ['liwan_platform'], features: { 'users.limit': 10 }, digest: 'c'.repeat(64), compiler_version: 1 } })
      await markApplied(client, f.order)
    })
    if (source === 'billing_source') await seedSubscription(pool, { id: Math.floor(Math.random() * 1e12) + 1, tenantId: f.tenant })
    return f
  }

  it.each(['manual', 'billing_source'] as const)('requires observation for a %s tenant with no legacy billing subscription', async source => {
    const f = await sourceFixture(source)
    expect(await commercialRestoreGate(pool, { tenant_id: f.tenant, restore_id: f.approval, target: { database: f.restoredDatabase, filestore: f.restoredDatabase, host: 'restore.test' } }))
      .toEqual({ ready: false, reason: 'commercial_observer_unavailable' })
  })

  it.each(['manual', 'billing_source'] as const)('keeps the older %s restore waiting and verifies only matching readback', async source => {
    const f = await sourceFixture(source)
    expect(await runSharedJob(pool, f.id, f.adapter)).toMatchObject({ state: 'waiting_commercial_reconcile' })
    const repair = (await pool.query("SELECT payload FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure'", [f.tenant])).rows[0].payload
    expect(repair.authority.order_id).toBe(f.order)
    expect(await f.state()).toMatchObject({ state: 'queued', journal: { stage: 'waiting_commercial_reconcile' } })
    f.current()
    expect(await runSharedJob(pool, f.id, f.adapter)).toMatchObject({ state: 'verified' })
    expect(f.physicalRestores()).toBe(1)
  })

  it.each(['source', 'applied release', 'coverage', 'status'] as const)('refuses publication if %s changed after non-billing readback', async change => {
    const f = await sourceFixture('manual')
    const snapshot = await readCommercialRestoreSnapshot(pool, f.tenant)
    expect(await transaction(pool, client => revalidateCommercialRestorePublication(client, f.tenant, snapshot))).toBe(true)
    if (change === 'source') await pool.query("UPDATE shared_jobs SET state='failed' WHERE id=$1", [f.id])
    if (change === 'source') await transaction(pool, client => switchSource(client, { tenantId: f.tenant, to: 'billing_source', actor: 'test', reason: 'restore publication race' }))
    else if (change === 'applied release') {
      const id = randomUUID()
      await insertRelease(pool, { id, tenantId: f.tenant, source: 'manual', revisionId: randomUUID(), entitlement: { modules: [], features: {}, digest: 'd'.repeat(64), compiler_version: 1 } })
      await markApplied(pool, id)
    } else if (change === 'coverage') await pool.query('UPDATE entitlement_state SET coverage_revision=coverage_revision+1 WHERE control_tenant_id=$1', [f.tenant])
    else expect(await transaction(pool, client => setVendorSuspension(client, f.tenant, true))).toBe(true)
    expect(await transaction(pool, client => revalidateCommercialRestorePublication(client, f.tenant, snapshot))).toBe(false)
  })

  it('serializes publication behind a real manual grant without a tenant/state deadlock', async () => {
    const f = await sourceFixture('manual')
    const snapshot = await readCommercialRestoreSnapshot(pool, f.tenant)
    const writer = await pool.connect(), publisher = await pool.connect()
    let resume!: () => void, stateLocked!: () => void
    const stateReady = new Promise<void>(resolve => { stateLocked = resolve })
    const proceed = new Promise<void>(resolve => { resume = resolve })
    const writerClient = {
      async query(sql: string, params: unknown[]) {
        const result = await writer.query(sql, params)
        if (sql.startsWith('SELECT source,status,suspension_reason,applied_release_id FROM entitlement_state')) { stateLocked(); await proceed }
        return result
      },
      release() {},
    }
    const writerPool = { connect: async () => writerClient } as unknown as Pool
    let grant: Promise<unknown> | undefined, publication: Promise<boolean> | undefined
    try {
      await writer.query("SET statement_timeout='5s'")
      await publisher.query("SET statement_timeout='5s'")
      const writerPid = (await writer.query('SELECT pg_backend_pid() AS pid')).rows[0].pid
      const publisherPid = (await publisher.query('SELECT pg_backend_pid() AS pid')).rows[0].pid
      grant = grantPermanentEntitlement(writerPool, { tenantId: f.tenant, apps: ['crm'], replaces: undefined, actor: 'test', reason: 'Concurrent restore publication', dryRun: false })
      // Attach a rejection handler immediately: either failed transaction is part of the assertion below.
      void grant.catch(() => {})
      await stateReady
      await publisher.query('BEGIN')
      publication = revalidateCommercialRestorePublication(publisher, f.tenant, snapshot)
      void publication.catch(() => {})
      const deadline = Date.now() + 3000
      for (;;) {
        const blocked = (await pool.query('SELECT $1::int=ANY(pg_blocking_pids($2)) AS waiting', [writerPid, publisherPid])).rows[0].waiting
        if (blocked) break
        if (Date.now() >= deadline) throw Error('publication_did_not_wait_for_writer')
        await new Promise(resolve => setTimeout(resolve, 10))
      }
      resume()
      await expect(grant).resolves.toMatchObject({ outcome: 'granted' })
      await expect(publication).resolves.toBe(false)
      await publisher.query('COMMIT')
    } finally {
      resume()
      await publisher.query('ROLLBACK')
      await Promise.allSettled([grant, publication])
      await writer.query('RESET statement_timeout'); await publisher.query('RESET statement_timeout')
      writer.release(); publisher.release()
    }
  })

  it('quarantines a non-billing restore whose current source has ended, retaining its physical receipt and exact reason', async () => {
    const f = await sourceFixture('manual')
    await runSharedJob(pool, f.id, f.adapter)
    await transaction(pool, client => writeSourceStatus(client, 'manual', f.tenant, { status: 'ended' }))
    expect(await runSharedJob(pool, f.id, f.adapter)).toMatchObject({ state: 'needs_intervention' })
    expect(await f.state()).toMatchObject({ state: 'needs_intervention', receipt: { operation: 'restore', status: 'verified' } })
    expect((await pool.query("SELECT reason FROM audit_events WHERE subject=$1 AND action='operation.restore.needs_intervention'", [f.id])).rows).toEqual([{ reason: 'tenant_ended' }])
  })

  it('after finalization requeues an older commercial restore with waiting stage rather than verified', async () => {
    const f = await fixture(true)
    expect(await runSharedJob(pool, f.id, f.adapter)).toMatchObject({ state: 'waiting_commercial_reconcile' })
    expect(await f.state()).toMatchObject({ state: 'queued', journal: { stage: 'waiting_commercial_reconcile' }, lease_until: null })
    expect((await pool.query('SELECT consumed_at FROM shared_restore_approvals WHERE id=$1', [f.approval])).rows[0].consumed_at).not.toBeNull()
    expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='shared_restore.completed' AND subject=$1", [f.approval])).rows[0].n).toBe(1)
    // Jobs are permanent; stop the global dispatcher from claiming this fixture's queued jobs in later tests.
    await pool.query('UPDATE tenants SET operations_enabled=false WHERE id=$1', [f.tenant])
  })

  it('skips a waiting restore while repair is queued/running and verifies it on the next claim after a fake repair receipt', async () => {
    const f = await fixture(true)
    // Isolate the dispatcher to this fixture: other files' leftover queued jobs must not be claimed.
    await pool.query('UPDATE tenants SET operations_enabled=false WHERE id<>$1', [f.tenant])
    // Seed the intended post-finalize state directly, so the separate known
    // handoff bug above cannot prevent dispatcher/readback coverage from running.
    const attemptId = randomUUID()
    const receipt = { schemaVersion: 1, operation: 'restore', binding: f.job.binding, businessKey: businessKey(f.job), payloadDigest: payloadDigest(f.job), attemptId, sequence: 3, status: 'verified' }
    await pool.query("UPDATE shared_jobs SET journal=$2,receipt=$3 WHERE id=$1", [f.id, { schemaVersion: 1, job: f.job, attemptId, sequence: 3, stage: 'waiting_commercial_reconcile' }, receipt])
    await pool.query('UPDATE shared_restore_approvals SET consumed_at=clock_timestamp() WHERE id=$1', [f.approval])
    expect(await commercialRestoreGate(pool, { tenant_id: f.tenant, restore_id: f.approval, target: { database: f.restoredDatabase, filestore: f.restoredDatabase, host: `${f.job.binding.tenantId}.restore` }, runner: f.adapter.observeRestoreSubscription })).toMatchObject({ ready: false })
    const repairs = (await pool.query("SELECT id,payload FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure'", [f.tenant])).rows
    expect(repairs).toHaveLength(1)
    expect(repairs[0].payload).toMatchObject({ restore: true, binding: { database: f.restoredDatabase }, authority: { target_revision_id: f.applied } })

    let release!: () => void, started!: () => void
    const running = new Promise<void>(resolve => { started = resolve })
    const receiptGate = new Promise<void>(resolve => { release = resolve })
    f.adapter.subscriptionRunner = vi.fn(async ({ job, assertOwned }) => {
      expect(job.authority.order_id).toBe(f.order)
      expect(job.binding.database).toBe(f.restoredDatabase)
      await assertOwned()
      started()
      await receiptGate
      f.current()
      return { order_id: f.order, tenant_id: f.restoredDatabase, database: f.restoredDatabase, target_revision_id: f.applied,
        observed_entitlement_digest: 'c'.repeat(64), observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [] }
    })
    // Restore is older in the queue: the dispatcher must skip it and claim repair.
    const dispatched = dispatchSharedOnce(pool, f.adapter)
    try {
      await Promise.race([running, dispatched.then(() => { throw Error('dispatcher did not claim reconfigure') })])
      expect((await pool.query('SELECT state FROM shared_jobs WHERE id=$1', [repairs[0].id])).rows[0].state).toBe('running')
      expect(await dispatchSharedOnce(pool, f.adapter)).toEqual({ state: 'idle' })
      expect(await f.state()).toMatchObject({ state: 'queued', journal: { stage: 'waiting_commercial_reconcile' } })
    } finally { release(); await dispatched }
    expect((await pool.query('SELECT state,receipt FROM shared_jobs WHERE id=$1', [repairs[0].id])).rows[0]).toMatchObject({ state: 'verified', receipt: { target_revision_id: f.applied } })
    expect(await dispatchSharedOnce(pool, f.adapter)).toMatchObject({ state: 'verified' })
    expect(await f.state()).toMatchObject({ state: 'verified', journal: { stage: 'verified' } })
    expect((await f.state()).receipt).toEqual(receipt)
    expect(f.physicalRestores()).toBe(0)
    expect(f.adapter.subscriptionRunner).toHaveBeenCalledTimes(1)
    expect((await pool.query('SELECT consumed_at FROM shared_restore_approvals WHERE id=$1', [f.approval])).rows[0].consumed_at).not.toBeNull()
  }, 60000)

  it('requires physical receipt and exact tenant, approval, target and runtime scope for Compose authority', async () => {
    const f = await fixture(true)
    const backup = f.job.backup
    const backupJob = { schemaVersion: 1, operation: 'backup', requestId: backup.backupId, binding: f.job.binding } as const
    const jobId = randomUUID()
    await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason) VALUES($1,$2,$3,$4,$5,$6,7,'Authority fixture')",
      [jobId, f.tenant, businessKey(backupJob), backupJob, payloadDigest(backupJob), issuer])
    await pool.query("INSERT INTO shared_odoo_backups(backup_id,job_id,manifest_sha256,source_registry_revision) VALUES($1,$2,$3,1)",
      [backup.backupId, jobId, 'd'.repeat(64)])
    const runtime: SharedRuntimeConfig = {
      schemaVersion: 1, projectName: 'liwan-saas-restore-test', domainSuffix: 'isolated.test',
      composeFile: '/unused/compose.yml', envFile: '/unused/runtime.env', stateDir: '/unused',
    }
    await pool.query('INSERT INTO shared_odoo_restore_targets(approval_id,backup_id,control_tenant_id,target_database,source_binding,runtime_scope) VALUES($1,$2,$3,$4,$5,$6)',
      [f.approval, backup.backupId, f.tenant, f.restoredDatabase, f.job.binding, runtime.projectName])
    const identity = { tenantId: f.tenant, approvalId: f.approval, database: f.restoredDatabase }
    const resolve = (input = identity, scope = runtime) => transaction(pool, client => resolveCommercialOdooRestore(client, scope, input))
    await expect(resolve()).rejects.toThrow('shared_restore_approval_unavailable')
    await runSharedJob(pool, f.id, f.adapter)
    await expect(resolve()).resolves.toMatchObject({ binding: f.job.binding, restore: {
      approvalId: f.approval, backupId: backup.backupId, requestId: f.job.requestId, digest: payloadDigest(f.job),
    } })
    for (const foreign of [
      { ...identity, tenantId: randomUUID() }, { ...identity, approvalId: randomUUID() },
      { ...identity, database: f.job.binding.database },
    ]) await expect(resolve(foreign)).rejects.toThrow('shared_restore_approval_unavailable')
    await expect(resolve(identity, { ...runtime, projectName: 'liwan-saas-foreign' }))
      .rejects.toThrow('shared_restore_approval_unavailable')
    await pool.query('UPDATE shared_registry_bindings SET registry_revision=2 WHERE control_tenant_id=$1', [f.tenant])
    await expect(resolve()).rejects.toThrow('tenant_binding_mismatch')
  })

  it('keeps a suspended subscription with an active archived profile unpublished despite matching entitlement', async () => {
    const f = await fixture(true)
    f.current()
    await pool.query("UPDATE subscriptions SET state='suspended',revision=revision+1 WHERE id=$1", [f.subscription])
    expect(await runSharedJob(pool, f.id, f.adapter)).toMatchObject({ state: 'waiting_commercial_reconcile' })
    expect(await f.state()).toMatchObject({ state: 'queued', lease_until: expect.any(Date) })
  })

  it('keeps a restored profile with an obsolete expiry unpublished despite matching entitlement', async () => {
    const f = await fixture(true)
    f.current('2030-01-01')
    await transaction(pool, client => pushCommercialExpiry(client, f.subscription, '2030-02-01'))
    expect(await runSharedJob(pool, f.id, f.adapter)).toMatchObject({ state: 'waiting_commercial_reconcile' })
    expect(await f.state()).toMatchObject({ state: 'queued', lease_until: expect.any(Date) })
  })

  it('backs off a concurrent suspension without stopping the dispatcher', async () => {
    const f = await fixture(true)
    f.current()
    const runner = f.adapter.observeRestoreSubscription!
    f.adapter.observeRestoreSubscription = async input => {
      const observed = await runner(input)
      await pool.query("UPDATE subscriptions SET state='suspended',revision=revision+1 WHERE id=$1", [f.subscription])
      return observed
    }
    expect(await runSharedJob(pool, f.id, f.adapter)).toMatchObject({ state: 'waiting_commercial_reconcile' })
    expect(await f.state()).toMatchObject({ state: 'queued', lease_until: expect.any(Date) })
  })

  it('quarantines a permanently invalid observer while retaining the physical receipt', async () => {
    const f = await fixture(true)
    f.adapter.observeRestoreSubscription = async () => { throw Error('tenant_binding_mismatch') }
    expect(await runSharedJob(pool, f.id, f.adapter)).toMatchObject({ state: 'needs_intervention' })
    expect(await f.state()).toMatchObject({ state: 'needs_intervention',
      receipt: { operation: 'restore', status: 'verified' } })
  })

  it.each([
    ['restore_target_unverified', 'restore_target_unverified'],
    ['column "secret_name" of relation "x" does not exist', 'unrecognized_error'],
  ])('names the code that quarantined a restored target in the audit and the log: %s', async (message, code) => {
    const f = await fixture(true)
    f.adapter.observeRestoreSubscription = async () => { throw Error(message) }
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      expect(await runSharedJob(pool, f.id, f.adapter)).toMatchObject({ state: 'needs_intervention' })
      expect(log.mock.calls).toEqual([['[shared-worker] job %s quarantined: %s', f.id, code]])
    } finally { log.mockRestore() }
    expect((await pool.query("SELECT actor,action,reason FROM audit_events WHERE subject=$1", [f.id])).rows)
      .toEqual([{ actor: 'shared-worker', action: 'operation.restore.needs_intervention', reason: code }])
  })

  it('quarantines continued mismatch after the exact commercial repair was verified', async () => {
    const f = await fixture(true)
    await runSharedJob(pool, f.id, f.adapter)
    const repair = (await pool.query("SELECT id FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure'", [f.tenant])).rows[0]
    f.adapter.subscriptionRunner = async () => ({ order_id: f.order, database: f.restoredDatabase,
      target_revision_id: f.applied, observed_entitlement_digest: 'c'.repeat(64) })
    await runSharedJob(pool, repair.id, f.adapter)
    expect(await runSharedJob(pool, f.id, f.adapter)).toMatchObject({ state: 'needs_intervention', reason: 'commercial_reconcile_failed' })
    expect((await pool.query("SELECT reason FROM audit_events WHERE subject=$1 AND action='operation.restore.needs_intervention'", [f.id])).rows).toEqual([{ reason: 'commercial_reconcile_failed' }])
  })

  it('names the code that quarantined the commercial repair of a restored target', async () => {
    const f = await fixture(true)
    await runSharedJob(pool, f.id, f.adapter)
    const repair = (await pool.query("SELECT id FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure'", [f.tenant])).rows[0]
    f.adapter.subscriptionRunner = async () => { throw Error('restore_target_unverified') }
    await expect(runSharedJob(pool, repair.id, f.adapter)).rejects.toThrow('restore_target_unverified')
    expect((await pool.query("SELECT reason FROM audit_events WHERE subject=$1 AND action='operation.tenant.entitle.needs_intervention'", [repair.id])).rows).toEqual([{ reason: 'restore_target_unverified' }])
  })

  it('never substitutes a source observer when isolated commercial observation is unavailable', async()=>{
    const f=await fixture(true)
    delete f.adapter.observeRestoreSubscription
    f.adapter.observeSubscription=f.observeSubscription
    expect(await runSharedJob(pool,f.id,f.adapter)).toMatchObject({state:'waiting_commercial_reconcile'})
    expect(f.observeSubscription).not.toHaveBeenCalled()
    expect(await f.state()).toMatchObject({state:'queued',journal:{stage:'waiting_commercial_reconcile'}})
  })

  it('verifies a legacy tenant directly without observing or queueing commercial reconciliation', async () => {
    const f = await fixture(false)
    expect(await commercialRestoreGate(pool, { tenant_id: f.tenant })).toEqual({ ready: true })
    expect(await runSharedJob(pool, f.id, f.adapter)).toMatchObject({ state: 'verified' })
    expect(await f.state()).toMatchObject({ state: 'verified', journal: { stage: 'verified' } })
    expect(f.observeSubscription).not.toHaveBeenCalled()
    expect(f.physicalRestores()).toBe(1)
    expect((await pool.query("SELECT id FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure'", [f.tenant])).rows).toHaveLength(0)
  })
})
