// Isolated PostgreSQL admission evidence; all effects are fake. Run with -t 'one-off queue capacity'.
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { scratchUrl, seedOrder, setupScratch } from './shared-subscription-reconfigure.test.js'
import { processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { runSubscriptionReconfigure } from '../shared/subscription-reconfigure.js'
import { dispatchSharedOnce } from '../shared/job-dispatcher.js'

function barrier() {
  let release!: () => void
  const promise=new Promise<void>(resolve=>{release=resolve})
  return {promise,release}
}
describe.skipIf(!scratchUrl)('one-off queue capacity',()=>{
  const pool=new Pool({connectionString:scratchUrl,max:10})
  beforeAll(()=>setupScratch(pool))
  beforeEach(async()=>{await pool.query('TRUNCATE shared_job_events,shared_jobs CASCADE')})
  afterAll(async()=>{await pool.query('TRUNCATE shared_job_events,shared_jobs CASCADE');await pool.end()})
  async function queued() {
    const seeded=await seedOrder(pool)
    await processFulfillmentOutbox(pool,{limit:100})
    const id=(await pool.query('SELECT job_id AS id FROM fulfillment_effects WHERE order_id=$1',[seeded.order])).rows[0].id as string
    return {...seeded,id}
  }
  const state=async(id:string)=>(await pool.query('SELECT state,attempt_id,fence,journal,lease_until FROM shared_jobs WHERE id=$1',[id])).rows[0]
  it('serializes two tenant claims, keeps the loser pristine, then resumes it',async()=>{
    const a=await queued(), b=await queued(), entered=barrier(), finish=barrier()
    const before=new Map([[a.id,await state(a.id)],[b.id,await state(b.id)]])
    let active=0,maximum=0
    const runner=vi.fn(async(input:any)=>{
      active++;maximum=Math.max(active,maximum);entered.release()
      try {await finish.promise;return input.job.controlTenantId===a.tenant?a.receipt:b.receipt}
      finally {active--}
    })
    const runs=[a,b].map(s=>runSubscriptionReconfigure(pool,s.id,runner).then(result=>({id:s.id,result})))
    try {
      await entered.promise
      const loser=await Promise.race(runs)
      expect(loser.result).toEqual({state:'contended',reason:'one_off_capacity'})
      expect(await state(loser.id)).toEqual(before.get(loser.id))
      expect(runner).toHaveBeenCalledTimes(1)
      finish.release();await Promise.all(runs)
      expect((await runSubscriptionReconfigure(pool,loser.id,runner)).state).toBe('verified')
      expect(maximum).toBe(1);expect(runner).toHaveBeenCalledTimes(2)
    } finally {finish.release();await Promise.allSettled(runs)}
  })
  it('leaves cancellation and independent database work available while waiting',async()=>{
    const a=await queued(), b=await queued(), entered=barrier(), finish=barrier()
    const running=runSubscriptionReconfigure(pool,a.id,async()=>{entered.release();await finish.promise;return a.receipt})
    const runner=vi.fn(async()=>b.receipt)
    try {
      await entered.promise
      expect(await runSubscriptionReconfigure(pool,b.id,runner)).toEqual({state:'contended',reason:'one_off_capacity'})
      await pool.query("UPDATE shared_jobs SET state='failed' WHERE id=$1 AND state='queued'",[b.id])
      expect((await pool.query('SELECT 1 AS alive')).rows[0].alive).toBe(1)
      finish.release();await running
      await expect(runSubscriptionReconfigure(pool,b.id,runner)).rejects.toThrow('shared_job_not_claimable')
      expect(runner).not.toHaveBeenCalled();expect(await state(b.id)).toMatchObject({state:'failed',attempt_id:null,fence:'0'})
    } finally {finish.release();await Promise.allSettled([running])}
  })
  it('does not apply a release revoked during the wait',async()=>{
    const a=await queued(), b=await queued(), entered=barrier(), finish=barrier()
    const running=runSubscriptionReconfigure(pool,a.id,async()=>{entered.release();await finish.promise;return a.receipt})
    const runner=vi.fn(async()=>b.receipt)
    try {
      await entered.promise
      expect((await runSubscriptionReconfigure(pool,b.id,runner)).state).toBe('contended')
      await pool.query("UPDATE entitlement_releases SET authorized=false WHERE id=$1",[b.order])
      finish.release();await running
      await expect(runSubscriptionReconfigure(pool,b.id,runner)).rejects.toThrow('order_not_released')
      expect(runner).not.toHaveBeenCalled()
      expect((await pool.query('SELECT applied_revision_id FROM subscriptions WHERE id=$1',[b.subscription])).rows[0].applied_revision_id).toBe(b.previous)
    } finally {finish.release();await Promise.allSettled([running])}
  })
  it('allows a queued reconfigure while an independent capture runs',async()=>{
    const a=await queued(), b=await queued()
    // A running capture has separate admission; it must not block the heavy queue reservation.
    const capture=randomUUID()
    await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,attempt_id,fence,lease_until)
      VALUES($1::uuid,$2,$1::text,$3,$4,'platform',7,'Independent capture','running',$5,1,clock_timestamp()+interval '60 seconds')`,[capture,b.tenant,{operation:'capture',requestId:capture},'a'.repeat(64),randomUUID()])
    const subscriptionRunner=vi.fn(async(input:any)=>input.job.controlTenantId===a.tenant?a.receipt:b.receipt)
    expect((await dispatchSharedOnce(pool,{observe:vi.fn(),applyFenced:vi.fn(),subscriptionRunner})).state).toBe('verified')
    expect((await state(capture)).state).toBe('running')
  })
})
