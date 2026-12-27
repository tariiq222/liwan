import { beforeEach, expect, it, vi } from 'vitest'
import type { Pool } from 'pg'
import { dispatchSharedOnce } from './job-dispatcher.js'
import { expireSharedLeases, runSharedJob, type CaptureSlot } from './job-worker.js'
vi.mock('./job-worker.js', () => ({ expireSharedLeases: vi.fn(), runSharedJob: vi.fn() }))
beforeEach(() => { vi.resetAllMocks(); vi.mocked(expireSharedLeases).mockResolvedValue(0) })
it.each(['shared_job_not_claimable','shared_reconciliation_required'])('treats %s as candidate contention, not permission to retry an effect', async message => {
  const pool={query:async()=>({rows:[{id:'job-id'}]})} as unknown as Pool
  vi.mocked(runSharedJob).mockRejectedValue(new Error(message))
  expect(await dispatchSharedOnce(pool,{observe:vi.fn(),applyFenced:vi.fn()})).toEqual({state:'contended'})
  expect(runSharedJob).toHaveBeenCalledTimes(1)
})
it.each(['40P01','40001'])('gives way when PostgreSQL undoes a transaction for a concurrent one (%s), and logs the code alone', async code => {
  const pool={query:async()=>({rows:[{id:'job-id'}]})} as unknown as Pool
  const warn=vi.spyOn(console,'warn').mockImplementation(()=>{})
  const abort=Object.assign(new Error('deadlock detected on a customer row'),{code})
  vi.mocked(runSharedJob).mockRejectedValue(abort)
  expect(await dispatchSharedOnce(pool,{observe:vi.fn(),applyFenced:vi.fn()})).toEqual({state:'contended'})
  expect(runSharedJob).toHaveBeenCalledTimes(1)
  vi.mocked(expireSharedLeases).mockRejectedValue(abort)
  expect(await dispatchSharedOnce(pool,{observe:vi.fn(),applyFenced:vi.fn()})).toEqual({state:'contended'})
  expect(warn.mock.calls.map(call=>call.slice(1))).toEqual([[code],[code]])
  warn.mockRestore()
})
it('propagates adapter failure without retrying or reporting idle', async () => {
  const pool={query:async()=>({rows:[{id:'job-id'}]})} as unknown as Pool
  vi.mocked(runSharedJob).mockRejectedValue(new Error('effect_failed'))
  await expect(dispatchSharedOnce(pool,{observe:vi.fn(),applyFenced:vi.fn()})).rejects.toThrow('effect_failed')
  expect(runSharedJob).toHaveBeenCalledTimes(1)
})
it('does not select a candidate when expiry fails', async () => {
  const query=vi.fn()
  vi.mocked(expireSharedLeases).mockRejectedValue(new Error('database_disconnected'))
  await expect(dispatchSharedOnce({query} as unknown as Pool,{observe:vi.fn(),applyFenced:vi.fn()})).rejects.toThrow('database_disconnected')
  expect(query).not.toHaveBeenCalled(); expect(runSharedJob).not.toHaveBeenCalled()
})
it('refuses unconfigured execution without touching the database', async () => {
  const query=vi.fn()
  await expect(dispatchSharedOnce({query} as unknown as Pool)).rejects.toThrow('shared_adapter_unavailable')
  expect(query).not.toHaveBeenCalled()
})
it('expires leases before selecting eligible work and delegates trusted adapter', async () => {
  vi.mocked(expireSharedLeases).mockResolvedValue(1)
  vi.mocked(runSharedJob).mockResolvedValue({state:'needs_intervention'})
  const adapter={observe:vi.fn(),applyFenced:vi.fn()}
  const query=vi.fn(async(sql:string)=>{
    expect(expireSharedLeases).toHaveBeenCalled()
    expect(sql).toContain('queued.lease_until<=now()')
    expect(sql).toContain('tenant.operations_enabled=true')
    expect(sql).toContain('binding.enabled=true')
    expect(sql).toContain("queued.payload->>'operation' IN ('provision','backup','restore')")
    expect(sql).toContain("queued.payload->'binding'=jsonb_build_object(")
    expect(sql).toContain("'tenantId',binding.tenant_id")
    expect(sql).toContain("'database',binding.database_name")
    expect(sql).toContain("'filestore',binding.filestore")
    expect(sql).toContain("'registryRevision',binding.registry_revision")
    expect(sql).toContain("r.role = ANY(ARRAY['owner','operations']::text[])")
    expect(sql).toContain("queued.issuer LIKE '%:vendor-account'")
    expect(sql).toContain("a.status='active'")
    expect(sql).toContain('NOT EXISTS')
    expect(sql).toContain("'needs_intervention'")
    return {rows:[{id:'job-id'}]}
  })
  const pool={query} as unknown as Pool
  const captures={free:()=>true} as CaptureSlot
  expect(await dispatchSharedOnce(pool,adapter,captures)).toEqual({state:'needs_intervention'})
  expect(runSharedJob).toHaveBeenCalledWith(pool,'job-id',adapter,captures)
})
it('picks a queued backup only while the worker has a place for it, and every other kind always', async () => {
  const query=vi.fn(async(_sql:string)=>({rows:[]}))
  const adapter={observe:vi.fn(),applyFenced:vi.fn()}
  for(const captures of [{free:()=>true} as CaptureSlot,{free:()=>false} as CaptureSlot,undefined])await dispatchSharedOnce({query} as unknown as Pool,adapter,captures)
  const picks=query.mock.calls.map(([sql])=>sql)
  expect(picks.map(sql=>sql.includes('shared_jobs capturing'))).toEqual([true,false,false])
  for(const sql of picks)expect(sql).toContain("queued.payload->>'operation' IN ('provision','backup','restore')")
})
it('hands the loop a job closed as failed as nothing to wait for, not as a result it does not know', async () => {
  vi.mocked(runSharedJob).mockResolvedValue({state:'failed',reason:'workspace_held'})
  const pool={query:async()=>({rows:[{id:'job-id'}]})} as unknown as Pool
  expect(await dispatchSharedOnce(pool,{observe:vi.fn(),applyFenced:vi.fn()})).toEqual({state:'contended',reason:'workspace_held'})
})
it('returns idle when no eligible job exists', async () => {
  vi.mocked(runSharedJob).mockClear()
  const pool={query:async()=>({rows:[]})} as unknown as Pool
  expect(await dispatchSharedOnce(pool,{observe:vi.fn(),applyFenced:vi.fn()})).toEqual({state:'idle'})
  expect(runSharedJob).not.toHaveBeenCalled()
})
