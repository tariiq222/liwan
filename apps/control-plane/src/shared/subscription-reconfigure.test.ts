import { expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import { sharedReconfigureJobSchema } from '@liwan/commercial-contracts/shared'
import { reconfigureJobIdentity } from './job-store.js'
import { runSubscriptionReconfigure } from './subscription-reconfigure.js'

it.each([false,true])('keeps a direct reconfigure claim untouched at capacity before release/sink calls (recovery=%s)',async recover=>{
  const id=randomUUID(), tenant=randomUUID()
  const job=sharedReconfigureJobSchema.parse({schemaVersion:1 as const,requestId:randomUUID(),operation:'reconfigure' as const,controlTenantId:tenant,
    binding:{tenantId:'fixture',database:'fixture_db',filestore:'fixture_db',registryRevision:1},host:'fixture.test',
    authority:{order_id:randomUUID(),operation_id:randomUUID(),previous_revision_id:randomUUID(),target_revision_id:randomUUID(),
      entitlement:{modules:['liwan_platform'],features:{},digest:'a'.repeat(64),compiler_version:1},branches:{apply:[],archive:[]}}})
  const row={id,state:recover?'needs_intervention':'queued',payload:job,payload_digest:reconfigureJobIdentity(job).digest,fence:0,attempt_id:null}
  const before=structuredClone(row)
  const query=vi.fn(async(sql:string)=>{
    if(['BEGIN','COMMIT'].includes(sql)||sql.startsWith('SELECT pg_advisory'))return {rows:[],rowCount:0}
    if(sql.startsWith('SELECT * FROM shared_jobs'))return {rows:[row],rowCount:1}
    if(sql.startsWith('SELECT pg_try_advisory'))return {rows:[{acquired:true}],rowCount:1}
    if(sql.includes('FROM shared_jobs heavy'))return {rows:[{id:'other-tenant-running'}],rowCount:1}
    throw Error('unexpected query before capacity: '+sql)
  })
  const pool={connect:async()=>({query,release(){}})} as unknown as Pool
  const runner=vi.fn()
  expect(await runSubscriptionReconfigure(pool,id,runner,recover)).toEqual({state:'contended',reason:'one_off_capacity'})
  expect(row).toEqual(before);expect(runner).not.toHaveBeenCalled()
})
