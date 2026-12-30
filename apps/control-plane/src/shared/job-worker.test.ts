import { expect, it, vi } from 'vitest'
import type { Pool } from 'pg'
import { createCaptureSlot, recoverSharedJob, expireSharedLeases, runSharedJob } from './job-worker.js'
import { businessKey, payloadDigest } from './provisioning.js'
const id = 'ad03d956-efef-4f80-baf3-9c23ea46e945'
function fixture() {
  const binding = { tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1 }
  const job = { schemaVersion: 1, requestId: id, binding, operation: 'backup' }
  const row: Record<string, any> = { id, control_tenant_id: id, payload: job, business_key: businessKey(job), payload_digest: payloadDigest(job), issuer: 'vendor:vendor-account', actor_uid: 7, fence: 0, journal: null, state: 'queued' }
  const flags = { owned: true, enabled: true, authorized: true, rejectCompletion: false, unresolved: false, registryRevision: 1, revokeAfterClaim: false, loseVerifiedCommitAck: false, approvalConsumed: false, retries: 0, capacityBusy: false, claimBusy: false }
  const events: string[] = []
  const actions: string[] = []
  const reasons: Record<string, string> = {}
  let snapshot: { row: Record<string, any>; events: string[]; actions: string[]; approvalConsumed: boolean } | undefined
  const client = { release() {}, async query(sql: string, values: any[] = []) {
    const result = (rows: unknown[] = []) => ({ rows, rowCount: rows.length })
    if (sql === 'BEGIN') { snapshot = { row: structuredClone(row), events: [...events], actions: [...actions], approvalConsumed: flags.approvalConsumed }; return result() }
    if (sql === 'COMMIT') {
      snapshot = undefined
      if(flags.revokeAfterClaim && row.state==='running') flags.authorized=false
      if(flags.loseVerifiedCommitAck && row.state==='verified') { flags.loseVerifiedCommitAck=false; throw Error('connection_lost_after_verified_commit') }
      return result()
    }
    if (sql === 'ROLLBACK') {
      if (snapshot) {
        for (const key of Object.keys(row)) delete row[key]
        Object.assign(row, snapshot.row); events.splice(0, events.length, ...snapshot.events)
        actions.splice(0, actions.length, ...snapshot.actions); flags.approvalConsumed = snapshot.approvalConsumed
      }
      snapshot = undefined; return result()
    }
    if (sql.startsWith('SELECT pg_try_advisory')) return result([{ acquired: !flags.claimBusy }])
    if (sql.includes('FROM shared_jobs heavy')) return result(flags.capacityBusy ? [{id:'other-tenant-job'}] : [])
    if (sql.startsWith('SELECT pg_advisory')) return result()
    if (sql.startsWith('UPDATE shared_jobs SET lease_until=')) return result()
    if (sql.includes('FROM shared_onboardings')) return result()
    if (sql.includes("blocker.state='running'")) return result(flags.unresolved ? [{id:'another-job'}] : [])
    if (sql.startsWith('SELECT * FROM shared_jobs')) return result((sql.includes("state='queued'") ? row.state === 'queued' && !(sql.includes('lease_until IS NULL') && row.lease_until && row.lease_until > Date.now()) : sql.includes("state='needs_intervention'") ? row.state === 'needs_intervention' : flags.owned && row.state === 'running') ? [{ ...row }] : [])
    if (sql.includes('FROM vendor_accounts WHERE id')) return result(flags.authorized ? [{}] : [])
    if (sql.includes('FROM vendor_account_roles')) return result([{role:'sales_manager'},{role:'operations'}])
    if (sql.includes('FROM tenants')) return result([{}])
    if (sql.includes('FROM shared_registry_bindings')) return result([{ ...binding, registryRevision:flags.registryRevision, host:'a.invalid', enabled:flags.enabled }])
    if (sql.startsWith('UPDATE entitlement_state SET status_pushed=NULL')) return result()
    if (sql.startsWith('UPDATE shared_restore_approvals SET consumed_at=')) {
      if (flags.approvalConsumed) return result()
      flags.approvalConsumed = true
      return result([{ id: values[0], target_database: 'db_new' }])
    }
    if (sql.startsWith("UPDATE shared_jobs SET state='running'")) { Object.assign(row,{ state:'running',attempt_id:values[0],fence:values[1] }); return result() }
    if (sql.startsWith('INSERT INTO audit_events')) { if (values[2]) { actions.push(values[2]); reasons[values[2]] = values[4] } return result() }
    if (sql.startsWith('INSERT INTO shared_job_events')) { events.push(values[4]); if (values[5]?.retry) flags.retries++; return result() }
    if (sql.includes('FROM shared_job_events')) return result([{ n: String(flags.retries) }])
    if (sql.startsWith('UPDATE shared_jobs SET journal=') && sql.includes("state='verified'") && flags.rejectCompletion) return result()
    if (sql.startsWith('UPDATE shared_jobs SET journal=')) { row.journal=values[0]; if (sql.includes("state='verified'")) { row.state='verified'; row.receipt=values[1] }; return result([{id}]) }
    if (sql.startsWith("UPDATE shared_jobs SET state='queued',journal=$1,lease_until=")) { Object.assign(row,{ state:'queued',journal:values[0],lease_until:Date.now()+30000 }); return result([{id}]) }
    if (sql.startsWith("UPDATE shared_jobs SET state='needs_intervention'")) { row.state='needs_intervention'; return result() }
    throw Error('unexpected_sql:'+sql)
  } }
  return { inTransaction:()=>snapshot !== undefined, pool:{ connect:async()=>client } as unknown as Pool, row, flags, events, actions, reasons, job, present:{ state:'present', binding, businessKey:businessKey(job), payloadDigest:payloadDigest(job), verified:true } }
}
it('persists intent before effect and completes receipt only after exact readback', async () => {
  const f=fixture(); let effects=0
  const result=await runSharedJob(f.pool,id,{ observe:async()=>effects ? f.present : {state:'absent'}, applyFenced:async context=>{ await context.assertOwned(); expect(f.events).toEqual(['prepared','started']); effects++ } })
  expect(result.state).toBe('verified'); expect(effects).toBe(1)
  expect(f.events).toEqual(['prepared','started','verified']); expect(f.row.receipt.binding).toEqual(f.job.binding)
})
it('runs any other job to its end in the call itself, beside a running backup and under a release fence', async () => {
  const f=fixture(); let applied=false
  const captures=createCaptureSlot(); let end!:()=>void
  captures.start(()=>new Promise<void>(resolve=>{end=resolve})); captures.stop('release_in_progress')
  const applyFenced=vi.fn(async()=>{applied=true})
  const result=await runSharedJob(f.pool,id,{observe:async()=>applied ? f.present : {state:'absent'},applyFenced},captures)
  expect(result.state).toBe('verified'); expect(f.events).toEqual(['prepared','started','verified'])
  expect(applyFenced).toHaveBeenCalledExactlyOnceWith({job:f.job,attemptId:expect.any(String),fence:1,assertOwned:expect.any(Function)})
  expect(captures.free()).toBe(false); end(); await captures.settled()
})
it('claims no on-demand backup for a caller that brings no place for it', async () => {
  const f=fixture(); f.row.payload={...f.job,operation:'capture'}
  const capture=vi.fn()
  await expect(runSharedJob(f.pool,id,{observe:vi.fn(),applyFenced:vi.fn(),capture})).rejects.toThrow('shared_job_not_claimable')
  expect(f.row.state).toBe('queued'); expect(capture).not.toHaveBeenCalled()
})
it('has one place for a backup, frees it at its end, takes none once stopped and never rejects', async () => {
  const log=vi.spyOn(console,'error').mockImplementation(()=>{})
  const captures=createCaptureSlot()
  expect(captures.free()).toBe(true)
  captures.start(async()=>{throw Object.assign(new Error('synthetic disconnect postgres://secret@host'),{code:'08006'})})
  expect(captures.free()).toBe(false)
  await expect(captures.settled()).resolves.toBeUndefined()
  expect(captures.free()).toBe(true)
  expect(log.mock.calls).toEqual([['[shared-worker] workspace backup not closed, its lease will expire: %s','database_unavailable']])
  captures.stop('release_in_progress'); captures.stop('shared_worker_stopping')
  expect(captures.free()).toBe(false); expect(captures.stopping.reason.message).toBe('release_in_progress')
  log.mockRestore()
})
it('renews the lease all the while an observation outlasts it', async () => {
  vi.useFakeTimers()
  try {
    const f=fixture(); let renewals=0
    const client=await f.pool.connect()
    const pool={connect:async()=>({...client,query:async(sql:string,values?:unknown[])=>{ if(sql.startsWith('UPDATE shared_jobs SET lease_until='))renewals++; return client.query(sql,values) }})} as unknown as Pool
    let during=0
    await runSharedJob(pool,id,{observe:async()=>{ const before=renewals; await vi.advanceTimersByTimeAsync(300_000); during=renewals-before; return {state:'partial'} },applyFenced:vi.fn()})
    expect(during).toBe(20)
    const after=renewals
    await vi.advanceTimersByTimeAsync(300_000)
    expect(renewals).toBe(after)
  } finally { vi.useRealTimers() }
})
it('rejects stale ownership before effect and does not write a stale receipt', async () => {
  const f=fixture(); const applyFenced=vi.fn()
  await expect(runSharedJob(f.pool,id,{ observe:async()=>{ f.flags.owned=false; return {state:'absent'} },applyFenced })).rejects.toThrow('shared_lease_lost')
  expect(applyFenced).not.toHaveBeenCalled(); expect(f.events).toEqual([]); expect(f.row.receipt).toBeUndefined()
})
it('never repeats a started effect whose readback is absent', async () => {
  const f=fixture(); f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:2,stage:'started'}
  const applyFenced=vi.fn()
  expect((await runSharedJob(f.pool,id,{ observe:async()=>({state:'absent'}),applyFenced })).state).toBe('needs_intervention')
  expect(applyFenced).not.toHaveBeenCalled(); expect(f.events).toEqual(['needs_intervention'])
})
it('quarantines adapter crash without claiming success', async () => {
  const f=fixture()
  await expect(runSharedJob(f.pool,id,{ observe:async()=>({state:'absent'}),applyFenced:async()=>{throw Error('worker_crash')} })).rejects.toThrow('worker_crash')
  expect(f.events).toEqual(['prepared','started','needs_intervention']); expect(f.row.state).toBe('needs_intervention'); expect(f.row.receipt).toBeUndefined()
})
it('requeues a provision refused by a running usage observer instead of quarantining', async () => {
  const f=fixture()
  const result=await runSharedJob(f.pool,id,{ observe:async()=>({state:'absent'}),applyFenced:async()=>{throw Error('runtime_writer_present')} })
  expect(result).toEqual({ state:'contended', reason:'runtime_writer_present' })
  expect(f.row.state).toBe('queued'); expect(f.row.journal.stage).toBe('prepared'); expect(f.row.receipt).toBeUndefined()
  expect(f.events).toEqual(['prepared','started','prepared'])
  expect(f.row.journal.stage).toBe('prepared')
  // Backoff: the job cannot be claimed until its lease_until has passed.
  await expect(runSharedJob(f.pool,id,{ observe:async()=>({state:'absent'}),applyFenced:async()=>{} })).rejects.toThrow('shared_job_not_claimable')
  f.row.lease_until=Date.now()-1
  // The next claim executes the effect once from the prepared journal.
  let effects=0
  const again=await runSharedJob(f.pool,id,{ observe:async()=>effects ? f.present : {state:'absent'},applyFenced:async()=>{ effects++ } })
  expect(again.state).toBe('verified'); expect(effects).toBe(1)
})
it('records the real observation in the retry evidence, not a literal absent', async () => {
  const f=fixture(); const partial={ state:'absent' }
  const inserts:any[]=[]
  const connect=f.pool.connect as any
  const pool={ connect: async()=>{ const c=await connect(); return { release:()=>c.release(), query:(sql:string,v:any[])=>{ if(sql.startsWith('INSERT INTO shared_job_events')) inserts.push(v[5]); return c.query(sql,v) } } } } as unknown as Pool
  await runSharedJob(pool,id,{ observe:async()=>partial as any,applyFenced:async()=>{throw Error('runtime_writer_present')} })
  expect(inserts.find(e=>e.retry)?.observation).toBe(partial)
})
it('does not retry runtime_writer_present thrown from an observe after apply', async () => {
  const f=fixture(); let applied=false
  await expect(runSharedJob(f.pool,id,{ observe:async()=>{ if(applied) throw Error('runtime_writer_present'); return {state:'absent'} },applyFenced:async()=>{applied=true} })).rejects.toThrow('runtime_writer_present')
  expect(f.row.state).toBe('needs_intervention'); expect(f.events).toEqual(['prepared','started','needs_intervention'])
})
it('quarantines with runtime_writer_contended after 20 retries', async () => {
  const f=fixture(); f.flags.retries=20
  const result=await runSharedJob(f.pool,id,{ observe:async()=>({state:'absent'}),applyFenced:async()=>{throw Error('runtime_writer_present')} })
  expect(result).toEqual({ state:'needs_intervention', reason:'runtime_writer_contended' })
  expect(f.row.state).toBe('needs_intervention')
  const g=fixture(); g.flags.retries=19
  expect((await runSharedJob(g.pool,id,{ observe:async()=>({state:'absent'}),applyFenced:async()=>{throw Error('runtime_writer_present')} })).state).toBe('contended')
})
it('quarantines a writer found after the effects ran and never records it as absent', async () => {
  const f=fixture()
  await expect(runSharedJob(f.pool,id,{ observe:async()=>({state:'absent'}),applyFenced:async()=>{throw Error('runtime_writer_after_effect')} })).rejects.toThrow('runtime_writer_after_effect')
  expect(f.row.state).toBe('needs_intervention'); expect(f.events).toEqual(['prepared','started','needs_intervention'])
})
it('still quarantines every other adapter error', async () => {
  const f=fixture()
  await expect(runSharedJob(f.pool,id,{ observe:async()=>({state:'absent'}),applyFenced:async()=>{throw Error('target_mismatch')} })).rejects.toThrow('target_mismatch')
  expect(f.row.state).toBe('needs_intervention')
})
it.each(['partial','unknown'])('quarantines %s observation without an effect', async state => {
  const f=fixture(), applyFenced=vi.fn()
  expect((await runSharedJob(f.pool,id,{observe:async()=>({state}),applyFenced})).state).toBe('needs_intervention')
  expect(applyFenced).not.toHaveBeenCalled(); expect(f.row.receipt).toBeUndefined()
})
it.each([
  ['a known refusal of the effect', async()=>{throw Error('archive_limit')}, 'archive_limit'],
  ['any other text', async()=>{throw Error('password=hunter2 in /srv/liwan/env')}, 'unrecognized_error'],
  ['a database connection error', async()=>{throw Object.assign(Error('connect ECONNREFUSED 10.0.0.5'),{code:'ECONNREFUSED'})}, 'database_unavailable'],
])('audits and logs the code of a quarantine: %s', async (_name,applyFenced,code) => {
  const f=fixture(), log=vi.spyOn(console,'error').mockImplementation(()=>{})
  await expect(runSharedJob(f.pool,id,{observe:async()=>({state:'absent'}),applyFenced})).rejects.toThrow()
  expect(f.row.state).toBe('needs_intervention')
  expect(f.reasons['operation.backup.needs_intervention']).toBe(code)
  expect(log.mock.calls).toEqual([['[shared-worker] job %s quarantined: %s',id,code]])
  log.mockRestore()
})
it('names why the read-back of a quarantined job could not be made, or the state it returned', async () => {
  const log=vi.spyOn(console,'error').mockImplementation(()=>{})
  const f=fixture()
  await runSharedJob(f.pool,id,{observe:async(_job,onFailure)=>{onFailure?.(Error('backup_key_unavailable'));return {state:'unknown'}},applyFenced:vi.fn()})
  expect(f.reasons['operation.backup.needs_intervention']).toBe('backup_key_unavailable')
  const g=fixture()
  await runSharedJob(g.pool,id,{observe:async()=>({state:'partial'}),applyFenced:vi.fn()})
  expect(g.reasons['operation.backup.needs_intervention']).toBe('observed_partial')
  log.mockRestore()
})
it('audits no quarantine for a job that verified or whose lease was lost', async () => {
  const f=fixture(); let applied=false
  await runSharedJob(f.pool,id,{observe:async()=>applied ? f.present : {state:'absent'},applyFenced:async()=>{applied=true}})
  expect(f.actions).toEqual([])
  const g=fixture(), log=vi.spyOn(console,'error').mockImplementation(()=>{})
  await expect(runSharedJob(g.pool,id,{observe:async()=>{g.flags.owned=false;return {state:'absent'}},applyFenced:vi.fn()})).rejects.toThrow('shared_lease_lost')
  expect(g.actions).toEqual([]);expect(log).not.toHaveBeenCalled()
  log.mockRestore()
})
it('never invokes an effect against a disabled binding', async () => {
  const f=fixture(); f.flags.enabled=false
  const observe=vi.fn(), applyFenced=vi.fn()
  await expect(runSharedJob(f.pool,id,{observe,applyFenced})).rejects.toThrow('tenant_unavailable')
  expect(observe).not.toHaveBeenCalled(); expect(applyFenced).not.toHaveBeenCalled()
})
it('rejects a foreign effect readback instead of persisting a verified receipt', async () => {
  const f=fixture(); let applied=false
  await expect(runSharedJob(f.pool,id,{observe:async()=>applied ? {...f.present,binding:{...f.job.binding,tenantId:'foreign'}} : {state:'absent'},applyFenced:async()=>{applied=true} })).rejects.toThrow('tenant_binding_mismatch')
  expect(f.row.receipt).toBeUndefined(); expect(f.row.state).toBe('needs_intervention')
})
it('expires shared leases to intervention, never back to queued, except an AI push which is failed (blocks nothing)', async () => {
  const query=vi.fn(async(_sql:string)=>({rowCount:2,rows:[{id:'j1',control_tenant_id:'t1',state:'failed'},{id:'j2',control_tenant_id:'t1',state:'needs_intervention'}]}))
  const log=vi.spyOn(console,'error').mockImplementation(()=>{})
  expect(await expireSharedLeases({query} as unknown as Pool)).toBe(2)
  expect(log.mock.calls.map(call=>call[1])).toEqual(['j1','j2'])
  expect(log).toHaveBeenLastCalledWith('[shared-worker] job %s quarantined: %s','j2','lease_expired')
  log.mockRestore()
  const sql=query.mock.calls[0]?.[0] as string
  expect(sql).toContain("'failed' ELSE 'needs_intervention'")
  expect(sql).toContain('fence=fence+1')
  expect(sql).toContain('lease_until<=now()')
  expect(sql).not.toContain("'queued'")
  expect(sql).toContain('INSERT INTO audit_events')
  expect(sql).toContain('shared_job.lease_expired')
})
it('reports an expired on-demand backup as failed, not as an AI push or a quarantine', async () => {
  const query=vi.fn(async(_sql:string)=>({rowCount:1,rows:[{id:'j1',control_tenant_id:'t1',state:'failed',operation:'capture'}]}))
  const log=vi.spyOn(console,'error').mockImplementation(()=>{})
  expect(await expireSharedLeases({query} as unknown as Pool)).toBe(1)
  expect(query).toHaveBeenCalledTimes(1)
  expect(log.mock.calls).toEqual([['[shared-worker] workspace backup %s failed: %s','j1','lease_expired']])
  log.mockRestore()
})
it('rejects corrupted stored job digest before observing or applying effects', async () => {
  const f=fixture();f.row.payload_digest='0'.repeat(64)
  const observe=vi.fn(),applyFenced=vi.fn()
  await expect(runSharedJob(f.pool,id,{observe,applyFenced})).rejects.toThrow('shared_job_identity_corrupt')
  expect(observe).not.toHaveBeenCalled();expect(applyFenced).not.toHaveBeenCalled()
})
it('requires fresh matching readback inside completion instead of reusing an earlier observation', async () => {
  const f=fixture();let reads=0
  await expect(runSharedJob(f.pool,id,{observe:async()=>{reads++;return reads===1?{state:'absent'}:reads===2?f.present:{state:'unknown'}},applyFenced:async()=>{} })).rejects.toThrow('receipt_not_verified')
  expect(f.row.receipt).toBeUndefined();expect(f.row.state).toBe('needs_intervention')
})
it('recovers expired started work by readback only, without invoking an effect', async () => {
  const f=fixture();f.row.state='needs_intervention';f.row.attempt_id=id;f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:2,stage:'started'};f.row.attempt_id=id;f.row.fence=2
  const applyFenced=vi.fn()
  expect((await recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Inspect crashed worker',{observe:async()=>f.present,applyFenced})).state).toBe('verified')
  expect(applyFenced).not.toHaveBeenCalled();expect(f.row.receipt.binding).toEqual(f.job.binding)
})
it('keeps absent recovery quarantined without another creation', async () => {
  const f=fixture();f.row.state='needs_intervention';f.row.attempt_id=id;f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:2,stage:'started'}
  const applyFenced=vi.fn()
  expect((await recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Inspect absent effect',{observe:async()=>({state:'absent'}),applyFenced})).state).toBe('needs_intervention')
  expect(applyFenced).not.toHaveBeenCalled();expect(f.row.receipt).toBeUndefined()
})
it('completes an intervention journal on an operator recovery when the effect is present and verified', async () => {
  const f=fixture();f.row.state='needs_intervention';f.row.attempt_id=id;f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:3,stage:'needs_intervention'}
  const applyFenced=vi.fn()
  expect((await recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Recover intervention',{observe:async()=>f.present,applyFenced})).state).toBe('verified')
  expect(applyFenced).not.toHaveBeenCalled();expect(f.row.state).toBe('verified');expect(f.row.receipt.binding).toEqual(f.job.binding)
})
it('keeps an intervention journal on an operator recovery when the effect is absent', async () => {
  const f=fixture();f.row.state='needs_intervention';f.row.attempt_id=id;f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:3,stage:'needs_intervention'}
  const applyFenced=vi.fn()
  expect((await recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Recover absent',{observe:async()=>({state:'absent'}),applyFenced})).state).toBe('needs_intervention')
  expect(applyFenced).not.toHaveBeenCalled();expect(f.row.state).toBe('needs_intervention');expect(f.row.receipt).toBeUndefined()
})
it.each(['businessKey','payloadDigest'])('keeps an intervention journal on an operator recovery when the observed %s does not match', async (field) => {
  const f=fixture();f.row.state='needs_intervention';f.row.attempt_id=id;f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:3,stage:'needs_intervention'}
  const applyFenced=vi.fn()
  await expect(recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Recover mismatch',{observe:async()=>({...f.present,[field]:field==='payloadDigest'?'b'.repeat(64):'other'}),applyFenced})).rejects.toThrow('effect_identity_mismatch')
  expect(applyFenced).not.toHaveBeenCalled();expect(f.row.state).toBe('needs_intervention');expect(f.row.receipt).toBeUndefined()
})
it('never claims a job in intervention on the automatic worker path', async () => {
  const f=fixture();f.row.state='needs_intervention';f.row.attempt_id=id;f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:3,stage:'needs_intervention'}
  const observe=vi.fn(async()=>f.present),applyFenced=vi.fn()
  await expect(runSharedJob(f.pool,id,{observe,applyFenced})).rejects.toThrow('shared_job_not_claimable')
  expect(observe).not.toHaveBeenCalled();expect(f.row.state).toBe('needs_intervention');expect(f.row.receipt).toBeUndefined()
})
it('rolls back verified event when completion CAS loses ownership', async () => {
  const f = fixture(); f.flags.rejectCompletion = true
  let applied = false
  await expect(runSharedJob(f.pool, id, {
    observe: async () => applied ? f.present : { state: 'absent' },
    applyFenced: async () => { applied = true },
  })).rejects.toThrow('shared_lease_lost')
  expect(f.events).toEqual(['prepared', 'started', 'needs_intervention'])
  expect(f.row.receipt).toBeUndefined()
  expect(f.row.journal.sequence).toBe(3)
})
it('checks current recovery authority before reading any external effect', async () => {
  const f = fixture(); f.row.state = 'needs_intervention'; f.flags.authorized = false
  const observe = vi.fn(), applyFenced = vi.fn()
  await expect(recoverSharedJob(f.pool, id, { issuer: 'vendor:vendor-account', actorUid: 7 }, 'Revoked operator', { observe, applyFenced })).rejects.toThrow('shared_job_forbidden')
  expect(observe).not.toHaveBeenCalled()
  expect(applyFenced).not.toHaveBeenCalled()
  expect(f.row.state).toBe('needs_intervention')
})
it('rejects disabled recovery binding before external observation', async () => {
  const f = fixture(); f.row.state = 'needs_intervention'; f.flags.enabled = false
  const observe = vi.fn(async () => f.present), applyFenced = vi.fn()
  await expect(recoverSharedJob(f.pool, id, { issuer: 'vendor:vendor-account', actorUid: 7 }, 'Disabled tenant recovery', { observe, applyFenced })).rejects.toThrow('tenant_unavailable')
  expect(observe).not.toHaveBeenCalled()
  expect(applyFenced).not.toHaveBeenCalled()
})
it('refuses another operation when a tenant has unresolved work', async () => {
  const f = fixture(); f.flags.unresolved = true
  const observe = vi.fn(), applyFenced = vi.fn()
  await expect(runSharedJob(f.pool,id,{observe,applyFenced})).rejects.toThrow('shared_reconciliation_required')
  expect(f.row.state).toBe('queued'); expect(observe).not.toHaveBeenCalled()
})
it('never certifies an effect after registry revision changes', async () => {
  const f = fixture()
  await expect(runSharedJob(f.pool,id,{observe:async()=>({state:'absent'}),applyFenced:async()=>{f.flags.registryRevision=2}})).rejects.toThrow('tenant_binding_mismatch')
  expect(f.row.receipt).toBeUndefined()
  expect(f.events).toEqual(['prepared','started'])
})
it('refuses recovery journal belonging to a different attempt before observation', async () => {
  const f=fixture(); f.row.state='needs_intervention'; f.row.attempt_id='687674dc-5789-4a99-b151-12d69f010cc3'
  f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:2,stage:'started'}
  const observe=vi.fn(async()=>f.present), applyFenced=vi.fn()
  await expect(recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Inspect corrupt attempt',{observe,applyFenced})).rejects.toThrow('shared_job_identity_corrupt')
  expect(observe).not.toHaveBeenCalled()
})
it('validates queued journal identity before claiming or observing', async () => {
  const f=fixture()
  f.row.journal={schemaVersion:1,job:{...f.job,binding:{...f.job.binding,tenantId:'foreign'}},attemptId:id,sequence:2,stage:'started'}
  const observe=vi.fn(async()=>({state:'absent'})),applyFenced=vi.fn()
  await expect(runSharedJob(f.pool,id,{observe,applyFenced})).rejects.toThrow('tenant_binding_mismatch')
  expect(observe).not.toHaveBeenCalled()
  expect(f.row.state).toBe('queued')
  expect(f.row.fence).toBe(0)
})
it.each([String(Number.MAX_SAFE_INTEGER), '9007199254740993', '-1', 'not-a-fence'])('refuses unsafe stored fence %s before claiming', async fence => {
  const f=fixture(); f.row.fence=fence
  const observe=vi.fn(),applyFenced=vi.fn()
  await expect(runSharedJob(f.pool,id,{observe,applyFenced})).rejects.toThrow('shared_fence_invalid')
  expect(f.row.state).toBe('queued')
  expect(observe).not.toHaveBeenCalled()
})
it.each(['9007199254740993','-1','invalid'])('rejects unsafe recovery fence %s before observation', async fence => {
  const f=fixture(); f.row.state='needs_intervention'; f.row.fence=fence
  const observe=vi.fn(async()=>f.present),applyFenced=vi.fn()
  await expect(recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Check recovery fence',{observe,applyFenced})).rejects.toThrow('shared_fence_invalid')
  expect(observe).not.toHaveBeenCalled()
})
it.each(['absent','unknown','present'])('keeps claim-before-intent crash quarantined for %s readback', async state => {
  const f=fixture(); f.row.state='needs_intervention'; f.row.attempt_id=id; f.row.journal=null
  const applyFenced=vi.fn()
  const result=await recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Crash before prepared intent',{
    observe:async()=>state==='present'?f.present:{state},applyFenced,
  })
  expect(result.state).toBe('needs_intervention')
  expect(f.row.journal).toBeNull(); expect(f.row.receipt).toBeUndefined()
  expect(f.events).toEqual([]); expect(applyFenced).not.toHaveBeenCalled()
})
it('rejects malformed journal before external recovery observation', async () => {
  const f=fixture(); f.row.state='needs_intervention'; f.row.attempt_id=id
  f.row.journal={attemptId:id,sequence:'invalid'}
  const observe=vi.fn(),applyFenced=vi.fn()
  await expect(recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Inspect malformed journal',{observe,applyFenced})).rejects.toThrow()
  expect(observe).not.toHaveBeenCalled();expect(applyFenced).not.toHaveBeenCalled()
  expect(f.row.receipt).toBeUndefined()
})
it('rechecks ownership and authority after claim commit before first observation', async () => {
  const f=fixture();f.flags.revokeAfterClaim=true
  const observe=vi.fn(async()=>({state:'absent'})),applyFenced=vi.fn()
  await expect(runSharedJob(f.pool,id,{observe,applyFenced})).rejects.toThrow('shared_job_forbidden')
  expect(observe).not.toHaveBeenCalled();expect(applyFenced).not.toHaveBeenCalled()
  expect(f.row.receipt).toBeUndefined()
})
it('refuses exhausted journal sequence before appending an event', async () => {
  const f=fixture();f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:Number.MAX_SAFE_INTEGER,stage:'prepared'}
  const applyFenced=vi.fn()
  await expect(runSharedJob(f.pool,id,{observe:async()=>({state:'absent'}),applyFenced})).rejects.toThrow('shared_sequence_invalid')
  expect(f.events).toEqual([]);expect(applyFenced).not.toHaveBeenCalled()
})
it('executes a persisted restore job through the fenced adapter exactly once', async () => {
  const f=fixture()
  const job={schemaVersion:1,operation:'restore',requestId:id,binding:f.job.binding,approvalId:id,
    backup:{schemaVersion:1,backupId:id,binding:f.job.binding,databaseSha256:'a'.repeat(64),filestoreSha256:'b'.repeat(64),consistency:'verified'}}
  f.row.payload=job;f.row.business_key=businessKey(job);f.row.payload_digest=payloadDigest(job)
  const present={state:'present',binding:f.job.binding,businessKey:businessKey(job),payloadDigest:payloadDigest(job),verified:true}
  let consumed=0
  const result=await runSharedJob(f.pool,id,{
    observe:async()=>consumed?present:{state:'absent'},
    applyFenced:async context=>{ await context.assertOwned(); consumed++ },
  })
  expect(result.state).toBe('verified'); expect(consumed).toBe(1)
  expect(f.events).toEqual(['prepared','started','verified'])
  // The effect stage did not record the consumption, so the verified receipt
  // consumes the approval and records the completion audit exactly once.
  expect(f.flags.approvalConsumed).toBe(true)
  expect(f.actions.filter(action=>action==='shared_restore.completed')).toHaveLength(1)
  // Double dispatch cannot re-run the effect: the job is no longer claimable.
  await expect(runSharedJob(f.pool,id,{observe:vi.fn(),applyFenced:vi.fn()})).rejects.toThrow('shared_job_not_claimable')
  expect(consumed).toBe(1)
  expect(f.actions.filter(action=>action==='shared_restore.completed')).toHaveLength(1)
})
it('leaves an approval the effect stage already consumed alone and writes no second completion audit', async () => {
  const f=fixture(); f.flags.approvalConsumed=true
  const job={schemaVersion:1,operation:'restore',requestId:id,binding:f.job.binding,approvalId:id,
    backup:{schemaVersion:1,backupId:id,binding:f.job.binding,databaseSha256:'a'.repeat(64),filestoreSha256:'b'.repeat(64),consistency:'verified'}}
  f.row.payload=job;f.row.business_key=businessKey(job);f.row.payload_digest=payloadDigest(job)
  const present={state:'present',binding:f.job.binding,businessKey:businessKey(job),payloadDigest:payloadDigest(job),verified:true}
  let consumed=0
  const result=await runSharedJob(f.pool,id,{observe:async()=>consumed?present:{state:'absent'},applyFenced:async context=>{ await context.assertOwned(); consumed++ }})
  expect(result.state).toBe('verified')
  expect(f.actions.filter(action=>action==='shared_restore.completed')).toHaveLength(0)
})
it.each([
  { stage:'started' as const, verified:false },
  { stage:'verified' as const, verified:true },
])('recovers a restore from journal stage $stage by readback only, without a second approval consumption', async ({stage,verified}) => {
  const f=fixture()
  const job={schemaVersion:1,operation:'restore',requestId:id,binding:f.job.binding,approvalId:id,
    backup:{schemaVersion:1,backupId:id,binding:f.job.binding,databaseSha256:'a'.repeat(64),filestoreSha256:'b'.repeat(64),consistency:'verified'}}
  f.row.payload=job;f.row.business_key=businessKey(job);f.row.payload_digest=payloadDigest(job)
  f.row.state='needs_intervention';f.row.attempt_id=id;f.row.fence=2
  f.row.journal={schemaVersion:1,job,attemptId:id,sequence:2,stage}
  const present={state:'present',binding:f.job.binding,businessKey:businessKey(job),payloadDigest:payloadDigest(job),verified:true}
  const applyFenced=vi.fn()
  const observation = verified ? present : { state:'absent' }
  const result=await recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Recover restore',{observe:async()=>observation,applyFenced})
  expect(result.state).toBe(verified?'verified':'needs_intervention')
  expect(applyFenced).not.toHaveBeenCalled()
  // Recovery consumes the approval from the receipt only when the verified
  // restore was not already finalized by the effect stage.
  expect(f.flags.approvalConsumed).toBe(verified)
  expect(f.actions.filter(action=>action==='shared_restore.completed')).toHaveLength(verified?1:0)
})
it('rolls back recovery verified event when completion CAS fails', async () => {
  const f=fixture();f.row.state='needs_intervention';f.row.attempt_id=id;f.flags.rejectCompletion=true
  f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:2,stage:'started'}
  const applyFenced=vi.fn()
  await expect(recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Recovery CAS failure',{observe:async()=>f.present,applyFenced})).rejects.toThrow('shared_lease_lost')
  expect(f.row.state).toBe('needs_intervention')
  expect(f.row.journal.sequence).toBe(2)
  expect(f.row.journal.stage).toBe('started')
  expect(f.events).toEqual([])
  expect(f.row.receipt).toBeUndefined()
  expect(applyFenced).not.toHaveBeenCalled()
})
it('does not repeat a committed effect when verified commit acknowledgement is lost', async () => {
  const f=fixture();f.flags.loseVerifiedCommitAck=true
  let effects=0
  const adapter={observe:async()=>effects?f.present:{state:'absent'},applyFenced:async()=>{effects++}}
  await expect(runSharedJob(f.pool,id,adapter)).rejects.toThrow('connection_lost_after_verified_commit')
  expect(f.row.state).toBe('verified');expect(f.row.receipt).toBeDefined()
  expect(f.events).toEqual(['prepared','started','verified'])
  await expect(runSharedJob(f.pool,id,adapter)).rejects.toThrow('shared_job_not_claimable')
  expect(effects).toBe(1)
})
it('performs all execution observations outside control-plane transactions', async () => {
  const f=fixture();let effects=0
  const result=await runSharedJob(f.pool,id,{
    observe:async()=>{expect(f.inTransaction()).toBe(false);return effects?f.present:{state:'absent'}},
    applyFenced:async()=>{effects++},
  })
  expect(result.state).toBe('verified');expect(effects).toBe(1)
})
it('observes recovery outside transactions and rechecks fencing after readback', async () => {
  const f=fixture();f.row.state='needs_intervention';f.row.attempt_id=id
  f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:2,stage:'started'}
  let reads=0
  await expect(recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Recovery fencing race',{
    observe:async()=>{expect(f.inTransaction()).toBe(false);if(++reads===2)f.row.fence++;return f.present},applyFenced:vi.fn(),
  })).rejects.toThrow('shared_lease_lost')
  expect(f.events).toEqual([]);expect(f.row.receipt).toBeUndefined()
})
it.each(['authority','binding','journal','attempt'])('rejects recovery %s changes during unlocked observation', async change => {
  const f=fixture();f.row.state='needs_intervention';f.row.attempt_id=id
  f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:2,stage:'started'}
  let reads=0
  const applyFenced=vi.fn()
  await expect(recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Concurrent recovery change',{
    observe:async()=>{
      expect(f.inTransaction()).toBe(false)
      if(++reads===2){
        if(change==='authority')f.flags.authorized=false
        if(change==='binding')f.flags.registryRevision++
        if(change==='journal')f.row.journal={...f.row.journal,sequence:3}
        if(change==='attempt')f.row.attempt_id='81e71f13-a412-4d5d-b230-c6cd1dd45d35'
      }
      return f.present
    },applyFenced,
  })).rejects.toThrow()
  expect(f.events).toEqual([]);expect(f.row.receipt).toBeUndefined()
  expect(f.row.state).toBe('needs_intervention');expect(applyFenced).not.toHaveBeenCalled()
})
it.each(['absent','unknown','partial','foreign'])('refuses recovery success when second observation becomes %s', async state => {
  const f=fixture();f.row.state='needs_intervention';f.row.attempt_id=id
  f.row.journal={schemaVersion:1,job:f.job,attemptId:id,sequence:2,stage:'started'}
  let reads=0
  const applyFenced=vi.fn()
  await expect(recoverSharedJob(f.pool,id,{issuer:'vendor:vendor-account',actorUid:7},'Readback changed',{
    observe:async()=>++reads===1?f.present:state==='foreign'?{...f.present,binding:{...f.job.binding,tenantId:'foreign'}}:{state},applyFenced,
  })).rejects.toThrow()
  expect(reads).toBe(2);expect(f.events).toEqual([]);expect(f.row.receipt).toBeUndefined()
  expect(f.row.state).toBe('needs_intervention');expect(applyFenced).not.toHaveBeenCalled()
})
it('refuses before storage or claim when no trusted fenced effect adapter exists', async () => {
  const connect = vi.fn()
  await expect(runSharedJob({ connect } as unknown as Pool, 'ad03d956-efef-4f80-baf3-9c23ea46e945')).rejects.toThrow('shared_adapter_unavailable')
  expect(connect).not.toHaveBeenCalled()
})

it.each(['capacityBusy', 'claimBusy'] as const)('leaves a heavy job untouched before authority or attempt while %s, and starts when free', async flag => {
  const f=fixture(); f.flags[flag]=true
  const before=structuredClone(f.row), observe=vi.fn(async()=>({state:'absent'})), applyFenced=vi.fn()
  expect(await runSharedJob(f.pool,id,{observe,applyFenced})).toEqual({state:'contended',reason:'one_off_capacity'})
  expect(f.row).toEqual(before);expect(f.events).toEqual([]);expect(f.actions).toEqual([])
  expect(observe).not.toHaveBeenCalled();expect(applyFenced).not.toHaveBeenCalled()
  f.flags[flag]=false
  let applied=false
  expect((await runSharedJob(f.pool,id,{observe:async()=>applied?f.present:{state:'absent'},applyFenced:async()=>{applied=true}})).state).toBe('verified')
})
it('rechecks a grant revoked while queued for capacity without claiming or running', async()=>{
  const f=fixture();f.flags.capacityBusy=true
  const adapter={observe:vi.fn(async()=>({state:'absent'})),applyFenced:vi.fn()}
  expect((await runSharedJob(f.pool,id,adapter)).state).toBe('contended')
  f.flags.authorized=false;f.flags.capacityBusy=false
  await expect(runSharedJob(f.pool,id,adapter)).rejects.toThrow('shared_job_forbidden')
  expect(f.row.state).toBe('queued');expect(f.row.fence).toBe(0);expect(f.row.attempt_id).toBeUndefined()
  expect(adapter.observe).not.toHaveBeenCalled();expect(adapter.applyFenced).not.toHaveBeenCalled()
})
it('does not revive a job cancelled while waiting for capacity',async()=>{
  const f=fixture();f.flags.capacityBusy=true
  const adapter={observe:vi.fn(async()=>({state:'absent'})),applyFenced:vi.fn()}
  expect((await runSharedJob(f.pool,id,adapter)).state).toBe('contended')
  f.row.state='failed';f.flags.capacityBusy=false
  await expect(runSharedJob(f.pool,id,adapter)).rejects.toThrow('shared_job_not_claimable')
  expect(f.row.fence).toBe(0);expect(adapter.observe).not.toHaveBeenCalled()
})
