import { access, mkdtemp, readFile, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Pool } from 'pg'
import { beforeEach, expect, it, vi } from 'vitest'
import { mockSessionQuery } from '../__tests__/helpers/vendor-session.js'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { hostOperatorActor, publishRegistryMutation, recoverRegistry, withFoundingExecutionDisabledRoute, withFoundingPublicationLock } from './registry-store.js'

const unsafe = vi.hoisted(() => new Set<string>())
const closure = vi.hoisted(() => ({ attempt: undefined as any }))
vi.mock('../billing-source/founding-execution.js', async original => ({ ...await original<typeof import('../billing-source/founding-execution.js')>(),
  readTenantFoundingExecution: async () => closure.attempt,
  markFoundingExecutionClosing: async (_pool: unknown, proof: {binding:{control_tenant_id:string}}, options?: { preserveConfirmed?: boolean }) => { if (closure.attempt?.state === 'confirmed') { if (options?.preserveConfirmed) return; throw Error('founding_execution_confirmed') }; unsafe.add(proof.binding.control_tenant_id) },
  requireFoundingExecutionPublication: async (_client: unknown, permit: {state:string}, completed: boolean) => { if (permit.state !== (completed ? 'delivered' : 'publishing')) throw Error('founding_execution_unconfirmed') },
  requireFoundingRegistryPublication: async (_client: unknown, tenant: string, permit?: {state:string;binding:{control_tenant_id:string}}) => { if (unsafe.has(tenant) && (permit?.state!=='delivered' || permit.binding.control_tenant_id!==tenant)) throw Error('founding_execution_unconfirmed'); return false },
}))
beforeEach(() => { unsafe.clear(); closure.attempt=undefined })
function fixture() {
  let revision = 3, transactionOpen = false
  const targets = ['a','b','c'].map((name, index) => ({ controlTenantId: `00000000-0000-4000-8000-00000000000${index + 1}`, tenantId: name,
    host: `${name}.invalid`, database: `db_${name}`, filestore: `db_${name}`, enabled: true, registryRevision: 1, retired: false }))
  const audits: number[] = []
  const query = async (sql: string, args: any[] = []) => {
    const result = (rows: unknown[] = []) => ({ rows, rowCount: rows.length })
    if (sql==='BEGIN') transactionOpen=true
    if (sql==='COMMIT' || sql==='ROLLBACK') transactionOpen=false
    const session=mockSessionQuery(sql,args); if(session)return session
    if (['BEGIN','COMMIT','ROLLBACK'].includes(sql) || sql.includes('pg_advisory_') || sql.startsWith('INSERT INTO audit_events')) return result()
    if (sql.includes('FROM vendor_accounts WHERE id')) return result([{}])
    if (sql.includes('FROM vendor_account_roles')) return result([{role:'sales_manager'},{role:'operations'}])
    if (sql.includes('FROM tenant_deletion_requests') || sql.includes('FROM workspace_maintenance') || sql.includes('FROM shared_restore_approvals')) return result()
    if (sql.includes('FROM shared_registry_hosts')) return result([{control_tenant_id:targets[0]!.controlTenantId}])
    if (sql.startsWith('SELECT hosting_model FROM tenants')) return result([{hosting_model:'shared_managed'}])
    if (sql.includes('FROM shared_onboardings')) return result()
    if (sql.includes('FROM shared_jobs')) return result([{registry_revision:1}])
    if (sql.includes('FROM shared_registry_state')) return result([{ revision }])
    if (sql.startsWith('SELECT control_tenant_id FROM shared_registry_bindings')) return result(targets.filter(t => t.enabled).map(t => ({control_tenant_id:t.controlTenantId})))
    if (sql.includes('FROM shared_registry_bindings')) return result(targets.filter(t => !sql.includes('WHERE control_tenant_id') || t.controlTenantId === args[0]).map(({controlTenantId: _id,...target}) => target))
    if (sql.startsWith('UPDATE shared_registry_bindings')) { Object.assign(targets.find(t => t.controlTenantId === args[3])!, { host:args[0], enabled:args[1], registryRevision:args[2] }); return result() }
    if (sql.startsWith('UPDATE shared_registry_state')) { revision=args[0]; return result() }
    if (sql.startsWith('INSERT INTO shared_registry_hosts')) return result()
    if (sql.startsWith('INSERT INTO shared_registry_audit')) { if (audits.includes(args[0])) throw Error('duplicate_snapshot_revision'); audits.push(args[0]); return result() }
    throw Error('unexpected_sql:'+sql)
  }
  const pool = { connect: async () => ({ query, release() {} }) } as unknown as Pool
  return { pool, targets, audits, transactionOpen: () => transactionOpen }
}
it('recovery disables each unresolved route with a unique revision while retaining the healthy route', async () => {
  const f = fixture(), path=join(await mkdtemp(join(tmpdir(),'liwan-founding-registry-')),'registry.json')
  unsafe.add(f.targets[0]!.controlTenantId); unsafe.add(f.targets[1]!.controlTenantId)
  await writeFile(path, JSON.stringify({schemaVersion:1,snapshotRevision:0,targets:[]}))
  const current=await recoverRegistry(f.pool,path,hostOperatorActor(),'Recover provisional routes')
  expect(current.snapshotRevision).toBe(5)
  expect(f.audits).toEqual([4,5])
  expect(JSON.parse(await readFile(path,'utf8')).targets.map((row: {enabled:boolean})=>row.enabled)).toEqual([false,false,true])
})

const identity = { binding: { subscription_id:41,source_revision:3,job_id:'10000000-0000-4000-8000-000000000001',request_id:'20000000-0000-4000-8000-000000000001',
  control_tenant_id:'00000000-0000-4000-8000-000000000001',attempt_id:'30000000-0000-4000-8000-000000000001',fence:1,payload_digest:'a'.repeat(64),founding_digest:'b'.repeat(64),host:'a.invalid',database:'db_a',filestore:'db_a' },
  grant:{execution_id:'40000000-0000-4000-8000-000000000001',generation:1,deadline_at:null} }
it('recovers only the exact pending delivered founding without disabling or incrementing its original route', async () => {
  const f=fixture(),path=join(await mkdtemp(join(tmpdir(),'liwan-founding-pending-')),'registry.json')
  f.targets[0]!.registryRevision=2
  unsafe.add(identity.binding.control_tenant_id)
  await writeFile(`${path}.pending`,JSON.stringify({snapshotRevision:3,sourceConfirmationRequired:true}))
  const current=await recoverRegistry(f.pool,path,hostOperatorActor(),'Recover exact delivered publication',{...identity,state:'delivered'} as any)
  expect(current.snapshotRevision).toBe(3)
  expect(f.targets[0]).toMatchObject({enabled:true,registryRevision:2})
  expect(f.audits).toEqual([])
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it.each(['pending-revision','missing-source-marker','false-source-marker','missing-pending','route-revision','target'] as const)('refuses a delivered permit for unrelated %s recovery without changing the route', async changed => {
  const f=fixture(),path=join(await mkdtemp(join(tmpdir(),'liwan-founding-pending-denied-')),'registry.json')
  f.targets[0]!.registryRevision=changed==='route-revision'?4:2
  if(changed==='target')f.targets[0]!.host='other.invalid'
  if(changed!=='missing-pending')await writeFile(`${path}.pending`,JSON.stringify({snapshotRevision:changed==='pending-revision'?2:3,...(changed==='missing-source-marker'?{}:{sourceConfirmationRequired:changed!=='false-source-marker'})}))
  await expect(recoverRegistry(f.pool,path,hostOperatorActor(),'Reject unrelated delivery recovery',{...identity,state:'delivered'} as any)).rejects.toThrow()
  expect(f.targets[0]!.enabled).toBe(true)
  expect(f.audits).toEqual([])
  if(changed!=='missing-pending')await access(`${path}.pending`)
})
it('repeated closure readback preserves the exact disabled revision without inventing a pending revision', async () => {
  const f=fixture(),path=join(await mkdtemp(join(tmpdir(),'liwan-founding-disabled-')),'registry.json')
  closure.attempt={...identity,state:'closing'}
  await withFoundingExecutionDisabledRoute(f.pool,path,identity,async()=>{expect(f.transactionOpen()).toBe(false)})
  const bytes=await readFile(path,'utf8')
  expect(f.audits).toEqual([4])
  await withFoundingExecutionDisabledRoute(f.pool,path,identity,async()=>{expect(f.transactionOpen()).toBe(false)})
  expect(f.audits).toEqual([4])
  expect(await readFile(path,'utf8')).toBe(bytes)
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it('serializes a source delivery confirmation against competing closure publication without holding row locks remotely', async () => {
  const f=fixture(),path=join(await mkdtemp(join(tmpdir(),'liwan-founding-serial-')),'registry.json')
  f.targets[0]!.enabled=false
  const {controlTenantId,...target}=f.targets[0]!
  closure.attempt={...identity,state:'closing'}
  const actor={issuer:vendorActorIssuer('test-vendor'),actorUid:7}
  const publishing={...identity,state:'publishing' as const},delivered={...identity,state:'delivered' as const}
  let finalized=false
  await publishRegistryMutation(f.pool,path,actor,{controlTenantId,expectedSnapshotRevision:3,target:{...target,enabled:true,registryRevision:2},reason:'Activate exact test founding'},
    {founding:{permit:publishing,confirm:async()=>{
      expect(f.transactionOpen()).toBe(false)
      expect(f.targets[0]!.enabled).toBe(false)
      await expect(withFoundingExecutionDisabledRoute(f.pool,path,identity,async()=>{})).rejects.toThrow('registry_lock_unavailable')
      return delivered
    },onPublished:async()=>{
      expect(f.transactionOpen()).toBe(false)
      expect(JSON.parse(await readFile(path,'utf8')).targets[0].enabled).toBe(true)
      await expect(withFoundingExecutionDisabledRoute(f.pool,path,identity,async()=>{})).rejects.toThrow('registry_lock_unavailable')
      finalized=true
    }}})
  expect(JSON.parse(await readFile(path,'utf8')).targets[0].enabled).toBe(true)
  expect(finalized).toBe(true)
})

it('denies and durably disables a visible provisional route when final source confirmation fails', async () => {
  const f=fixture(),path=join(await mkdtemp(join(tmpdir(),'liwan-founding-final-failure-')),'registry.json')
  f.targets[0]!.enabled=false
  const {controlTenantId,...target}=f.targets[0]!
  const actor={issuer:vendorActorIssuer('test-vendor'),actorUid:7}
  await expect(publishRegistryMutation(f.pool,path,actor,{controlTenantId,expectedSnapshotRevision:3,target:{...target,enabled:true,registryRevision:2},reason:'Activate exact test founding'},
    {founding:{permit:{...identity,state:'publishing'},confirm:async()=>({...identity,state:'delivered'}),onPublished:async()=>{throw Error('founding_execution_expired')}}})).rejects.toThrow('founding_execution_expired')
  expect(f.audits).toEqual([4,5])
  expect(JSON.parse(await readFile(path,'utf8')).targets.map((row:{enabled:boolean})=>row.enabled)).toEqual([false,true,true])
  await expect(access(`${path}.pending`)).rejects.toThrow()
})

it('recovery confirmation failure disables its existing provisional route before releasing publication ownership', async () => {
  const f=fixture(),path=join(await mkdtemp(join(tmpdir(),'liwan-founding-recovery-failure-')),'registry.json')
  await writeFile(path,JSON.stringify({schemaVersion:1,snapshotRevision:3,targets:f.targets.map(({controlTenantId:_id,...target})=>target)}))
  unsafe.add(f.targets[0]!.controlTenantId)
  await expect(withFoundingPublicationLock(f.pool,path,async()=>{throw Error('founding_execution_expired')})).rejects.toThrow('founding_execution_expired')
  expect(JSON.parse(await readFile(path,'utf8')).targets.map((row:{enabled:boolean})=>row.enabled)).toEqual([false,true,true])
  expect(f.audits).toEqual([4])
  await expect(access(`${path}.pending`)).rejects.toThrow()
})

it('republishes validated healthy routes after committed confirmation followed by a local readback failure', async () => {
  const f=fixture(),path=join(await mkdtemp(join(tmpdir(),'liwan-founding-confirmed-failure-')),'registry.json')
  f.targets[0]!.enabled=false
  const {controlTenantId,...target}=f.targets[0]!
  const actor={issuer:vendorActorIssuer('test-vendor'),actorUid:7}
  await expect(publishRegistryMutation(f.pool,path,actor,{controlTenantId,expectedSnapshotRevision:3,target:{...target,enabled:true,registryRevision:2},reason:'Activate exact test founding'},
    {founding:{permit:{...identity,state:'publishing'},confirm:async()=>({...identity,state:'delivered'}),onPublished:async()=>{
      closure.attempt={...identity,state:'confirmed'}
      throw Error('synthetic_post_confirmation_readback_failed')
    }}})).rejects.toThrow('synthetic_post_confirmation_readback_failed')
  expect(f.audits).toEqual([4])
  expect(JSON.parse(await readFile(path,'utf8')).targets.map((row:{enabled:boolean})=>row.enabled)).toEqual([true,true,true])
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
