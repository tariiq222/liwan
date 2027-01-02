import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { setup, url } from '../__tests__/commercial-helpers.js'
import { createRelease } from '../commercial/catalog-releases.js'
import { foundingRetryFixture } from '../billing-source/__tests__/founding-retry-support.js'
import { NO_PRODUCTS } from '../billing-source/__tests__/support.js'
import { requestFoundingRetry } from '../billing-source/founding-retry.js'
import { runSharedJob } from './job-worker.js'
import { createOdooAdapter, reconcileOdooOnboardings } from './odoo-adapter.js'
import { openEffectChannel } from './effect-channel.js'
import { businessKey,payloadDigest } from './provisioning.js'

vi.mock('./effect-channel.js', async original => ({ ...await original<typeof import('./effect-channel.js')>(), openEffectChannel: vi.fn() }))

const suite=url?describe:describe.skip
suite('source admission is enforced on the genuine original founding worker path',()=>{
  let pool:Pool,fixture:Awaited<ReturnType<typeof foundingRetryFixture>>,database:string
  beforeAll(async()=>{
    database=`liwan_control_scratch_fadapter${randomUUID().replaceAll('-','').slice(0,8)}`
    const adminUrl=new URL(url!);adminUrl.pathname='/postgres'
    const admin=new Pool({connectionString:adminUrl.toString()})
    try{await admin.query(`CREATE DATABASE ${database}`)}finally{await admin.end()}
    const dsn=new URL(url!);dsn.pathname=`/${database}`
    pool=new Pool({connectionString:dsn.toString(),max:8})
    const {version}=await setup(pool)
    await createRelease(pool,{issuer:'founding-adapter',actorUid:7},{catalog_version:version,reason:'Founding admission fixture release'},NO_PRODUCTS)
    fixture=await foundingRetryFixture(pool)
  })
  afterAll(async()=>{
    await fixture?.close();await pool?.end()
    if(!database)return
    const dsn=new URL(url!);dsn.pathname='/postgres'
    const admin=new Pool({connectionString:dsn.toString()})
    try{await admin.query(`DROP DATABASE ${database} WITH (FORCE)`)}finally{await admin.end()}
  })
  const original=async()=>{
    const f=await fixture.create(null,{original:true})
    expect((await pool.query('SELECT state,attempt_id,fence FROM shared_jobs WHERE id=$1',[f.jobId])).rows[0])
      .toEqual({state:'queued',attempt_id:null,fence:'0'})
    return f
  }
  const state=async(jobId:string)=>(await pool.query('SELECT j.state,e.state AS execution_state FROM shared_jobs j LEFT JOIN billing_source_founding_executions e ON e.job_id=j.id WHERE j.id=$1',[jobId])).rows[0]
  it('refuses an original source job on a synthetic physical adapter with no execution source',async()=>{
    const f=await original();delete f.adapter.foundingExecution
    await expect(runSharedJob(pool,f.jobId,f.adapter)).rejects.toThrow('founding_execution_unavailable')
    expect(await state(f.jobId)).toMatchObject({execution_state:'closing'})
    expect((await pool.query('SELECT 1 FROM shared_effects WHERE tenant_id=$1',[f.payload.binding.tenantId])).rowCount).toBe(0)
  })
  it('consumes the original exact job attempt before the physical effect and never exposes permit.state to it',async()=>{
    const f=await original(),apply=f.adapter.applyFenced
    f.adapter.applyFenced=async input=>{
      const current=(await pool.query('SELECT * FROM billing_source_founding_executions WHERE job_id=$1',[f.jobId])).rows[0]
      expect(current.state).toBe('consumed')
      expect(input.jobId).toBe(f.jobId)
      expect(Object.keys(input.foundingExecution!).sort()).toEqual(['binding','grant'])
      expect(input.foundingExecution!.binding).toMatchObject({job_id:f.jobId,attempt_id:input.attemptId,fence:input.fence,control_tenant_id:f.tenantId})
      return apply(input)
    }
    expect(await runSharedJob(pool,f.jobId,f.adapter)).toMatchObject({state:'verified'})
    expect(f.executionActions).toEqual(['issue','consume'])
    expect((await pool.query('SELECT 1 FROM shared_effects WHERE tenant_id=$1',[f.payload.binding.tenantId])).rowCount).toBe(1)
  })
  it('never requeues or admits a replacement attempt after a consumed grant meets runtime contention',async()=>{
    const f=await original()
    f.adapter.applyFenced=async()=>{throw Error('runtime_writer_present')}
    expect(await runSharedJob(pool,f.jobId,f.adapter)).toEqual({state:'needs_intervention',reason:'runtime_writer_contended'})
    expect(await state(f.jobId)).toEqual({state:'needs_intervention',execution_state:'closing'})
    await expect(requestFoundingRetry(pool,f.config,{subscriptionId:f.id,actor:f.actor,operator:'cli:operator',reason:'Inspect consumed founding',dryRun:false})).rejects.toThrow('founding_execution_attempt_exists')
    expect(f.executionActions).toEqual(['issue','consume'])
  })
  it('holds a physically verified source job when the source reader is lost before route activation',async()=>{
    const f=await original()
    await runSharedJob(pool,f.jobId,f.adapter)
    delete f.adapter.foundingExecution
    await reconcileOdooOnboardings(pool,f.config,f.adapter,()=>{})
    expect(await state(f.jobId)).toMatchObject({execution_state:'closing'})
    expect((await pool.query('SELECT status FROM tenants WHERE id=$1',[f.tenantId])).rows[0].status).toBe('needs_intervention')
    expect((await pool.query('SELECT enabled FROM shared_registry_bindings WHERE control_tenant_id=$1',[f.tenantId])).rows[0].enabled).toBe(false)
    expect((await pool.query('SELECT founding IS NOT NULL AS retained FROM shared_onboardings WHERE job_id=$1',[f.jobId])).rows[0].retained).toBe(true)
  })
  it.each([false,true])('the production adapter sends only exact proof and rechecks source at every host permit (refuse=%s)',async refused=>{
    const f=await original(),source=f.adapter.foundingExecution!,requests:unknown[]=[],approvals:unknown[]=[]
    let statusCalls=0,applied=false
    vi.stubGlobal('fetch',async(address:string,options:RequestInit)=>{
      expect(address).toBe(`https://source.example.test/api/v1/integration/subscriptions/${f.id}/founding-execution`)
      const request=JSON.parse(options.body as string)
      const response=request.action==='status' && ++statusCalls===3 && refused?{ok:false,reason:'terminal'}:await source(request)
      return new Response(JSON.stringify(response),{status:200,headers:{'content-type':'application/json'}})
    })
    vi.mocked(openEffectChannel).mockImplementation(input=>{
      const request=input.request as any;requests.push(request)
      const stages=['runtime','reserve','install','policy','password','admin','complete','release'];let step=0,stopped=false
      const next=()=>queueMicrotask(()=>{
        if(stopped)return
        if(request.action==='observe'){
          input.onLine(JSON.stringify({result:applied?{state:'present',binding:f.payload.binding,businessKey:businessKey(f.payload),payloadDigest:payloadDigest(f.payload),verified:true}:{state:'absent'}}));input.onClose(0)
        }else if(step<stages.length)input.onLine(JSON.stringify({permit:stages[step++]}))
        else{applied=true;input.onLine('{"result":{"applied":true}}');input.onClose(0)}
      })
      next()
      return {send:message=>{approvals.push(message);next()},stop:()=>{stopped=true;input.onClose(null)}}
    })
    try{
      const adapter=createOdooAdapter(pool,f.config,new AbortController().signal)
      if(refused)await expect(runSharedJob(pool,f.jobId,adapter)).rejects.toThrow('shared_effect_unverified')
      else expect(await runSharedJob(pool,f.jobId,adapter)).toMatchObject({state:'verified'})
      const request=requests.find((value:any)=>value.action==='apply') as any
      expect(Object.keys(request.foundingExecution).sort()).toEqual(['binding','grant'])
      expect(approvals).toHaveLength(refused?1:8)
      for(const approval of approvals)expect(approval).toEqual({proceed:true,foundingExecution:request.foundingExecution})
      expect(applied).toBe(!refused)
      if(refused)expect(await state(f.jobId)).toMatchObject({execution_state:'closing'})
    }finally{vi.unstubAllGlobals();vi.mocked(openEffectChannel).mockReset()}
  })
})
