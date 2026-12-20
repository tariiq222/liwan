import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool as PgPool } from 'pg'
import { randomUUID } from 'node:crypto'
import { access, mkdtemp, readFile, realpath, rm } from 'node:fs/promises'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { migrate } from '../db.js'
import { publishOdooRestore, realRestoreHost, reconcileRestorePublication } from '../shared/odoo-backup.js'
import { publishRegistryMutation } from '../shared/registry-store.js'
import { businessKey, payloadDigest } from '../shared/provisioning.js'
import { runSubscriptionReconfigure } from '../shared/subscription-reconfigure.js'
import type { SharedRuntimeConfig } from '../shared/runtime-config.js'
import type { ObserveRunner } from '../shared/subscription-reconcile.js'
import type { Pool, PoolClient } from 'pg'
import type { SharedJob } from '@liwan/commercial-contracts/shared'
import { requestRestorePublication, dispatchRestorePublication, restorePublication } from '../shared/restore-publication.js'
import { vendorAccount, replaceRoles } from './helpers/vendor-session.js'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { seedAgreement, seedCharge } from './commercial-helpers.js'

const fsFault = vi.hoisted(() => ({ renameTarget: '' }))
vi.mock('node:fs/promises', async original => {
  const fs = await original<typeof import('node:fs/promises')>()
  return { ...fs, rename: async (...paths: Parameters<typeof fs.rename>) => {
    if (String(paths[1]) === fsFault.renameTarget) throw Object.assign(new Error('injected restore rename failure'), { code: 'EIO' })
    return fs.rename(...paths)
  } }
})

const tenant = 'ad03d956-efef-4f80-baf3-9c23ea46e945'
const job: Extract<SharedJob, {operation:'restore'}> = {
  schemaVersion: 1, operation: 'restore', requestId: tenant, approvalId: tenant,
  binding: { tenantId: 'legacy', database: 'db_source', filestore: 'db_source', registryRevision: 1 },
  backup: { schemaVersion: 1, backupId: tenant, binding: { tenantId: 'legacy', database: 'db_source', filestore: 'db_source', registryRevision: 1 }, databaseSha256: 'a'.repeat(64), filestoreSha256: 'b'.repeat(64), consistency: 'verified' },
}

const source = process.env.CONTROL_TEST_DATABASE_URL
const url = source ? (() => { const u = new URL(source); if (!['localhost','127.0.0.1','::1'].includes(u.hostname)) throw Error('scratch_required'); if (!u.pathname.startsWith('/liwan_control_scratch_')) throw Error('scratch_required'); return u.toString() })() : undefined

describe.skipIf(!url)('durable publication (live PG, physical observation seam)', () => {
  const pool = new PgPool({ connectionString: url, max: 10 })
  const issuer = vendorActorIssuer(`restore-commercial-${randomUUID()}`), actor = { issuer, actorUid: 7 }
  let root = '', runtime: SharedRuntimeConfig
  beforeAll(async () => {
    await migrate(pool)
    root = await realpath(await mkdtemp(join(tmpdir(), 'liwan-restore-commercial-')))
    runtime = { schemaVersion: 1, projectName: 'liwan-restore-commercial-'+randomUUID().slice(0,8), composeFile: join(root,'compose.yml'), envFile: join(root,'env'), stateDir: root, domainSuffix: 'restore.invalid' }
    await vendorAccount(pool, ['sales_manager', 'operations'], 7)
  })
  afterAll(async () => { await pool.end(); if (root) await rm(root, { recursive: true, force: true }) })

  async function fixture(commercial: boolean) {
    const tenant = randomUUID(), approval = randomUUID(), backupId = randomUUID(), customer = randomUUID(), subscription = randomUUID(), applied = randomUUID(), older = randomUUID(), order = randomUUID()
    const slug = `t${tenant.replaceAll('-','')}`, database = `liwan_scratch_${randomUUID().replaceAll('-','')}`, target = `liwan_scratch_${randomUUID().replaceAll('-','')}`
    const binding = { tenantId: slug, database, filestore: database, registryRevision: 1 }
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Restore fixture','saas','dedicated_managed',$2,true)", [tenant, slug])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.invalid`, database])
    await pool.query("INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by) VALUES($1,$2,$3,$4,$4,'{}',$5,$6,'fixture','verified',$7)", [backupId,tenant,slug,database,'a'.repeat(64),'b'.repeat(64),issuer])
    await pool.query("INSERT INTO shared_restore_approvals(id,backup_id,control_tenant_id,target_database,reason,expires_at,consumed_at) VALUES($1,$2,$3,$4,'Restored fixture',now()+interval '1 hour',now())", [approval,backupId,tenant,target])
    const backupJob: SharedJob = {schemaVersion:1,operation:'backup',requestId:backupId,binding}
    const backupJobId = randomUUID()
    await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state) VALUES($1,$2,$3,$4,$5,$6,7,'Backup fixture','verified')", [backupJobId,tenant,businessKey(backupJob),backupJob,payloadDigest(backupJob),issuer])
    await pool.query("INSERT INTO shared_odoo_backups(backup_id,job_id,manifest_sha256,source_registry_revision) VALUES($1,$2,$3,1)", [backupId,backupJobId,'d'.repeat(64)])
    await pool.query('INSERT INTO shared_odoo_restore_targets(approval_id,backup_id,control_tenant_id,target_database,source_binding,runtime_scope) VALUES($1,$2,$3,$4,$5,$6)', [approval,backupId,tenant,target,binding,runtime.projectName])
    const restored: SharedJob = { ...job, requestId: randomUUID(), approvalId: approval, binding, backup: { ...job.backup, backupId, binding } }
    const receipt = { schemaVersion:1,operation:'restore',binding,businessKey:businessKey(restored),payloadDigest:payloadDigest(restored),attemptId:randomUUID(),sequence:3,status:'verified' }
    await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,receipt) VALUES($1,$2,$3,$4,$5,$6,7,'Verified restore fixture','verified',$7)", [randomUUID(),tenant,businessKey(restored),restored,payloadDigest(restored),issuer,receipt])
    if (commercial) {
      await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Paid fixture',$2)", [customer,tenant])
      await pool.query('INSERT INTO subscriptions(id,customer_id,tenant_id) VALUES($1,$2,$3)', [subscription,customer,tenant])
      await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id,agreement_id) VALUES($1,$2,2,$3,$4,$5)', [applied,subscription,{ entitlement: { modules:['liwan_platform'],features:{'users.limit':10},digest:'c'.repeat(64),compiler_version:'1' } },await seedCharge(pool, subscription), await seedAgreement(pool, subscription)])
      await pool.query("UPDATE subscriptions SET applied_revision_id=$2,state='active',revision=revision+1 WHERE id=$1", [subscription,applied])
      await pool.query("INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'change',$4,$5,'paid','applied',$6,'fixture',100,'SAR',2)", [order,customer,subscription,await seedCharge(pool, subscription),applied,randomUUID()])
    }
    const observe = async () => ({ state:'present',verified:true,binding,businessKey:businessKey(restored),payloadDigest:payloadDigest(restored) })
    let observed: Awaited<ReturnType<ObserveRunner>> = { commercial_revision_id:older,commercial_digest:'b'.repeat(64),branches:[],status:'active',commercial_valid_until:null }
    const runner: ObserveRunner = async input => { expect(input.database).toBe(target); return observed }
    const reopen = () => publishOdooRestore(pool,runtime,actor,approval,observe,{runner})
    return { tenant,approval,subscription,applied,target,order,runner,reopen,observe, current: () => { observed={commercial_revision_id:applied,commercial_digest:'c'.repeat(64),branches:[],status:'active',commercial_valid_until:null} } }
  }

  it('queues once, worker publishes and repeated dispatch does not repeat publication', async () => {
    const f = await fixture(false)
    for (let i=0;i<2;i++) expect(await requestRestorePublication(pool,runtime,actor,f.tenant,f.approval,'Restore confirmed')).toMatchObject({status:'queued'})
    expect((await pool.query('SELECT 1 FROM shared_restore_publications WHERE approval_id=$1',[f.approval])).rowCount).toBe(1)
    await dispatchRestorePublication(pool,runtime,{observe:f.observe})
    expect(await restorePublication(pool,f.tenant,f.approval)).toMatchObject({status:'published',host:realRestoreHost(f.approval,runtime.domainSuffix)})
    const registry = JSON.parse(await readFile(join(root,'restore-registry','registry.json'),'utf8'))
    expect(registry.targets.filter((t:{database:string})=>t.database===f.target)).toHaveLength(1)
    expect(await dispatchRestorePublication(pool,runtime,{observe:f.observe})).toEqual({state:'idle'})
  })
  /** A pool whose publication transaction reports an injected failure at COMMIT instead of the real outcome.
   * `lands` lets the real COMMIT execute first; `onInsert` observes the attempt before its audit row is written. */
  function failingAtCommit(pool: Pool, fail: { code: string; lands?: boolean; until?: () => boolean; onInsert?: (auditId: string) => Promise<void> }): Pool {
    return { query: pool.query.bind(pool), connect: async () => {
      const client = await pool.connect()
      const query = client.query
      const release = client.release.bind(client)
      let publication = false
      client.query = (async (sql: string, values?: unknown[]) => {
        if (sql.startsWith('INSERT INTO audit_events') && values?.[2] === 'shared_odoo_restore.route_published') {
          await fail.onInsert?.(values[0] as string)
          publication = true
        }
        if (sql === 'COMMIT' && publication && (fail.until?.() ?? true)) {
          publication = false
          if (fail.lands) await Reflect.apply(query, client, [sql])
          throw Object.assign(new Error('injected publication commit failure'), { code: fail.code })
        }
        return Reflect.apply(query, client, [sql, values])
      }) as PoolClient['query']
      client.release = (error) => { client.query = query; client.release = release; release(error) }
      return client
    } } as unknown as Pool
  }
  it.each([
    { outcome: 'explicit rejection', code: '23514', committed: false },
    { outcome: 'unacknowledged rollback', code: 'ECONNRESET', committed: false },
    { outcome: 'unacknowledged success', code: 'ECONNRESET', committed: true },
  ])('after $outcome at COMMIT a verified route is kept and an unverified one waits for reconciliation', async ({ code, committed }) => {
    const f = await fixture(false)
    const path = join(root, 'restore-registry', 'registry.json')
    const snapshot = () => readFile(path, 'utf8').catch((error: NodeJS.ErrnoException) => {
      if (error.code === 'ENOENT') return null
      throw error
    })
    const before = await snapshot()
    const readAuditCount = async () => (await pool.query("SELECT 1 FROM audit_events WHERE subject=$1 AND action='shared_odoo_restore.route_published'", [f.approval])).rowCount
    const failing = failingAtCommit(pool, { code, lands: committed, onInsert: async auditId => {
      expect(JSON.parse((await snapshot())!).targets).toContainEqual(expect.objectContaining({ database: f.target }))
      expect(JSON.parse(await readFile(`${path}.pending`, 'utf8'))).toMatchObject({ approvalId: f.approval, auditId, previous: before })
    } })
    const publish = publishOdooRestore(failing, runtime, actor, f.approval, f.observe)
    if (committed) {
      await expect(publish).resolves.toMatchObject({ database: f.target })
      expect(JSON.parse((await snapshot())!).targets).toContainEqual(expect.objectContaining({ database: f.target }))
    } else {
      // The barrier outlives every failed publication on real PostgreSQL: the rolled-back audit row is absent, no retry
      // supersedes it, and reconciliation alone reopens the registry.
      await expect(publish).rejects.toMatchObject({ code: 'restore_publication_unverified' })
      expect(await snapshot()).toBe(before)
      expect(await readAuditCount()).toBe(0)
      expect(JSON.parse(await readFile(`${path}.pending`, 'utf8'))).toMatchObject({ approvalId: f.approval, previous: before })
      await expect(f.reopen()).rejects.toMatchObject({ code: 'restore_publication_unverified' })
      expect(await reconcileRestorePublication(pool, runtime)).toMatchObject({ approvalId: f.approval, committed: false })
      await expect(f.reopen()).resolves.toMatchObject({ database: f.target })
    }
    expect(await readAuditCount()).toBe(1)
    await expect(readFile(`${path}.pending`, 'utf8')).rejects.toMatchObject({ code: 'ENOENT' })
  })
  it('keeps its barrier and records no publication when the registry rename fails', async () => {
    const f = await fixture(false)
    const stateDir = await mkdtemp(join(root, 'unwritable-route-'))
    const registry = join(stateDir, 'restore-registry', 'registry.json')
    fsFault.renameTarget = registry
    try {
      await expect(publishOdooRestore(pool, { ...runtime, stateDir }, actor, f.approval, f.observe)).rejects.toMatchObject({ code: 'restore_publication_unverified' })
    } finally { fsFault.renameTarget = '' }
    await expect(readFile(registry, 'utf8')).rejects.toMatchObject({ code: 'ENOENT' })
    expect(JSON.parse(await readFile(`${registry}.pending`, 'utf8'))).toMatchObject({ approvalId: f.approval, previous: null })
    expect((await pool.query("SELECT 1 FROM audit_events WHERE subject=$1 AND action='shared_odoo_restore.route_published'", [f.approval])).rowCount).toBe(0)
    expect(await reconcileRestorePublication(pool, { ...runtime, stateDir })).toMatchObject({ approvalId: f.approval, committed: false })
    await expect(readFile(`${registry}.pending`, 'utf8')).rejects.toMatchObject({ code: 'ENOENT' })
  })
  it('repairs a publication that failed behind its own barrier, then publishes it again', async () => {
    const f = await fixture(false)
    await requestRestorePublication(pool,runtime,actor,f.tenant,f.approval,'Restore confirmed')
    const path = join(root, 'restore-registry', 'registry.json')
    let failures = 1
    const failing = failingAtCommit(pool, { code: '23514', until: () => failures-- > 0 })
    expect(await dispatchRestorePublication(failing, runtime, { observe: f.observe })).toEqual({ state: 'needs_intervention', approvalId: f.approval })
    expect(await restorePublication(pool,f.tenant,f.approval)).toMatchObject({status:'needs_intervention',code:'restore_publication_unverified'})
    await access(`${path}.pending`)
    // The next pass repairs the registry and the row under the publication lock, and the publication runs again in it.
    expect(await dispatchRestorePublication(failing, runtime, { observe: f.observe })).toEqual({ state: 'published', approvalId: f.approval })
    expect(await restorePublication(pool,f.tenant,f.approval)).toMatchObject({status:'published',code:null,host:realRestoreHost(f.approval,runtime.domainSuffix)})
    await expect(access(`${path}.pending`)).rejects.toThrow()
    expect((await pool.query("SELECT 1 FROM audit_events WHERE subject=$1 AND action='shared_odoo_restore.route_published'", [f.approval])).rowCount).toBe(1)
  })
  it('wrong tenant cannot request or inspect an approval', async () => {
    const f = await fixture(false)
    await expect(requestRestorePublication(pool,runtime,actor,randomUUID(),f.approval,'Wrong tenant')).rejects.toThrow()
    await expect(restorePublication(pool,randomUUID(),f.approval)).rejects.toThrow()
    expect((await pool.query('SELECT 1 FROM shared_restore_publications WHERE approval_id=$1',[f.approval])).rowCount).toBe(0)
  })
  it('revocation between queue and dispatch prevents publication', async () => {
    const f = await fixture(false)
    await requestRestorePublication(pool,runtime,actor,f.tenant,f.approval,'Restore confirmed')
    await replaceRoles(pool,7,['sales_manager'])
    try {
      await dispatchRestorePublication(pool,runtime,{observe:f.observe})
      expect(await restorePublication(pool,f.tenant,f.approval)).toMatchObject({status:'needs_intervention'})
    } finally { await replaceRoles(pool,7,['sales_manager','operations']) }
  })
  it('changed physical observation stays closed with safe error, no automatic requeue', async () => {
    const f = await fixture(false)
    await requestRestorePublication(pool,runtime,actor,f.tenant,f.approval,'Restore confirmed')
    await dispatchRestorePublication(pool,runtime,{observe:async()=>({state:'unknown'})})
    expect(await restorePublication(pool,f.tenant,f.approval)).toMatchObject({status:'needs_intervention',code:'restore_publication_unverified'})
    expect(await requestRestorePublication(pool,runtime,actor,f.tenant,f.approval,'Retry request')).toMatchObject({status:'needs_intervention'})
  })
  it('a commercial reconciliation wait does not block another tenant publication', async () => {
    const waiting=await fixture(true), ready=await fixture(false)
    await requestRestorePublication(pool,runtime,actor,waiting.tenant,waiting.approval,'Waiting for policy')
    await requestRestorePublication(pool,runtime,actor,ready.tenant,ready.approval,'Restore confirmed')
    await dispatchRestorePublication(pool,runtime,{observe:job=>job.operation==='restore' && job.approvalId===waiting.approval?waiting.observe():ready.observe()},{runner:waiting.runner})
    expect(await restorePublication(pool,ready.tenant,ready.approval)).toMatchObject({status:'published'})
    expect(await restorePublication(pool,waiting.tenant,waiting.approval)).toMatchObject({status:'queued',code:'commercial_reconciliation_pending'})
  })

  it('keeps commercial publication queued without an isolated observer and never creates its route',async()=>{
    runtime={...runtime,projectName:runtime.projectName+'-gate'}
    const f=await fixture(true)
    await requestRestorePublication(pool,runtime,actor,f.tenant,f.approval,'Wait for isolated observer')
    await dispatchRestorePublication(pool,runtime,{observe:f.observe})
    expect(await restorePublication(pool,f.tenant,f.approval)).toMatchObject({status:'queued',code:'commercial_reconciliation_pending',host:null})
    const registry = await readFile(join(root,'restore-registry','registry.json'),'utf8').then(bytes => JSON.parse(bytes)).catch((error: NodeJS.ErrnoException) => {
      if (error.code === 'ENOENT') return { targets: [] }
      throw error
    })
    expect(registry.targets.some((t:{database:string})=>t.database===f.target)).toBe(false)
  })

})
