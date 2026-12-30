// Isolated PostgreSQL admission evidence; all effects are fake. Run with -t 'one-off queue capacity'.
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { scratchUrl, seedOrder, setupScratch } from './shared-subscription-reconfigure.test.js'
import { processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { runSubscriptionReconfigure } from '../shared/subscription-reconfigure.js'
import { dispatchSharedOnce } from '../shared/job-dispatcher.js'
import { createCaptureSlot, type SharedFencedAdapter } from '../shared/job-worker.js'
import { bindJob, businessKey, payloadDigest } from '../shared/provisioning.js'
import { grantPlatformActor, platformJobActor } from '../platform/actors.js'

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
  it('starts a later capture past an older heavy queue head while another tenant runs a heavy job',async()=>{
    const active=await queued(), waiting=await queued(), captureTenant={tenant:randomUUID()}
    // Capture needs a workspace/binding, not a paid order with a pending fulfillment outbox entry.
    const slug='t'+captureTenant.tenant.replaceAll('-',''), database='liwan_scratch_'+captureTenant.tenant.replaceAll('-','')
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Capture only','saas','shared_managed',$2,true)",[captureTenant.tenant,slug])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)',[captureTenant.tenant,slug,slug+'.test',database])
    const entered=barrier(), finish=barrier(), captureEntered=barrier(), finishCapture=barrier()
    const captures=createCaptureSlot()
    const heavy=runSubscriptionReconfigure(pool,active.id,async()=>{entered.release();await finish.promise;return active.receipt})
    const capture: NonNullable<SharedFencedAdapter['capture']>=vi.fn(async({assertOwned})=>{
      await assertOwned();captureEntered.release();await finishCapture.promise
      return {capturedAt:'2026-12-30T10:00:00.000Z'}
    })
    const observe=vi.fn(), applyFenced=vi.fn(), subscriptionRunner=vi.fn()
    try {
      await entered.promise
      // Use an actual grant and current registry binding: the production claim rechecks both.
      const grant=await grantPlatformActor(pool,{issuer:'on06-'+randomUUID(),subject:randomUUID(),user_id:7,
        capability:'backups.start',by:'test:operator',reason:'Capture past busy heavy queue'})
      const actor=platformJobActor(grant)
      const binding=(await pool.query(`SELECT tenant_id AS "tenantId",database_name AS database,filestore,
        registry_revision::float8 AS "registryRevision" FROM shared_registry_bindings WHERE control_tenant_id=$1`,[captureTenant.tenant])).rows[0]
      const payload=bindJob({schemaVersion:1,operation:'capture',requestId:randomUUID(),binding})
      const captureId=randomUUID()
      await pool.query("UPDATE shared_jobs SET created_at=clock_timestamp()-interval '1 minute' WHERE id=$1",[waiting.id])
      await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason)
        VALUES($1,$2,$3,$4,$5,$6,$7,'Capture after heavy queue head')`,
      [captureId,captureTenant.tenant,businessKey(payload),payload,payloadDigest(payload),actor.issuer,actor.actorUid])
      expect((await pool.query(`SELECT older.created_at<newer.created_at AS ordered FROM shared_jobs older,
        shared_jobs newer WHERE older.id=$1 AND newer.id=$2`,[waiting.id,captureId])).rows[0].ordered).toBe(true)
      const pristine=await state(waiting.id)
      expect(pristine).toMatchObject({state:'queued',attempt_id:null,fence:'0',journal:null})
      expect(captures.free()).toBe(true)
      expect(await dispatchSharedOnce(pool,{observe,applyFenced,subscriptionRunner,capture},captures))
        .toEqual({state:'contended',reason:'capture_started'})
      await captureEntered.promise
      expect(capture).toHaveBeenCalledTimes(1)
      expect((await state(active.id)).state).toBe('running')
      expect(await state(captureId)).toMatchObject({state:'running',attempt_id:expect.any(String),fence:'1'})
      expect(await state(waiting.id)).toEqual(pristine)
      expect((await pool.query('SELECT 1 FROM shared_job_events WHERE job_id=$1',[waiting.id])).rowCount).toBe(0)
      expect(observe).not.toHaveBeenCalled();expect(applyFenced).not.toHaveBeenCalled();expect(subscriptionRunner).not.toHaveBeenCalled()
      finishCapture.release();await captures.settled()
      expect((await state(captureId)).state).toBe('verified')
      expect(await state(waiting.id)).toEqual(pristine)
      finish.release();await heavy
      expect((await runSubscriptionReconfigure(pool,waiting.id,async()=>waiting.receipt)).state).toBe('verified')
    } finally {
      finishCapture.release();finish.release()
      await Promise.allSettled([heavy,captures.settled()])
    }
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
