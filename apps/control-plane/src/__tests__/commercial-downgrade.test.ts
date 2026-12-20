import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import * as orders from '../commercial/orders.js'
import * as settlements from '../commercial/settlements.js'
import { assertDowngradeFitsUsage, recordUsage } from '../commercial/usage.js'
import { url } from './commercial-helpers.js'
import { dealDesk, type DealDesk } from './helpers/agreements.js'
import type { AgreementTerms } from '@liwan/commercial-contracts'

describe('review-fix service exports',()=>{
  it('exports authorized cancellation',()=>expect(orders).toHaveProperty('cancelOrder'))
  it('exports manual refund consumer',()=>expect(settlements).toHaveProperty('processRefundOutbox'))
})
const suite=url?describe:describe.skip
suite('downgrade fail-closed usage guards',()=>{
  const pool=new Pool({connectionString:url,max:5})
  const now=new Date()
  let desk:DealDesk
  beforeAll(async()=>{desk=await dealDesk(pool)})
  afterAll(async()=>pool.end())
  /** What every customer here runs; a smaller one starts on the renewal day, and is judged when it is issued. */
  const deal={apps:['projects'],users:10,storage_mb:20480,extra_branches:3}
  const change=(f:any,over:Partial<AgreementTerms>,starts:'now'|'renewal'='renewal')=>desk.sell(f.customer,{...deal,...over,starts},{now})
  async function fixture(){
    const {id:customer,tenant}=await desk.customer()
    const {order}=await desk.sell(customer,deal,{now})
    await desk.settle(order.id)
    return {tenant,customer,subscription:order.subscription_id}
  }
  const metrics={'users.limit':1,'projects.max_projects':1,'storage.limit_mb':1,'branches.extra_limit':0}
  const gates:Record<string,string[]>={'users.limit':[],'projects.max_projects':['pmo.enabled'],'storage.limit_mb':[],'branches.extra_limit':[]}
  async function usage(f:any,over:any={},at=now){await recordUsage(pool,{tenant_id:f.tenant,observed_at:at,metrics:{...metrics,...over},limit_gates:gates,source:'regression'})}
  it.each([['users.limit',11,{users:10}],['storage.limit_mb',20479,{storage_mb:10240}]] as const)('rejects %s below latest usage with an exact field',async(field,used,smaller)=>{
    const f=await fixture()
    await usage(f,{[field]:used})
    await expect(change(f,field==='users.limit'?{users:used-9}:smaller)).rejects.toMatchObject({status:422,code:'downgrade_below_usage',field})
  })
  it('rejects a limit of an application below latest usage with an exact field',async()=>{
    const f=await fixture()
    await expect(gated(f,{'pmo.enabled':true,'projects.max_projects':10},{'pmo.enabled':true,'projects.max_projects':2},{'projects.max_projects':3})).rejects.toMatchObject({status:422,code:'downgrade_below_usage',field:'projects.max_projects'})
  })
  it('counts active plus pending extra branches, excluding HQ and archived',async()=>{
    const f=await fixture()
    await usage(f)
    for(const [name,kind,state] of [['HQ','hq','active'],['one','extra','active'],['two','extra','pending'],['old','extra','archived']])
      await pool.query('INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state) VALUES($1,$2,$3,$4,$5,$6,$7)',[randomUUID(),f.subscription,f.tenant,name,kind,kind==='hq'?'included':'paid',state])
    await expect(change(f,{extra_branches:1})).rejects.toMatchObject({status:422,code:'downgrade_below_usage',field:'branches.extra_limit'})
  })
  it('checks the branch limit even when it is not lowered, and needs no usage sample for it',async()=>{
    const f=await fixture()
    for(const name of ['one','two','three'])
      await pool.query('INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state) VALUES($1,$2,$3,$4,$5,$6,$7)',[randomUUID(),f.subscription,f.tenant,name,'extra','paid','active'])
    const client=await pool.connect()
    try{
      const run=(limit:number)=>assertDowngradeFitsUsage(client,{tenant_id:f.tenant,subscription_id:f.subscription,previous:{'branches.extra_limit':limit},target:{'branches.extra_limit':limit}})
      await expect(run(2)).rejects.toMatchObject({status:422,code:'downgrade_below_usage',field:'branches.extra_limit'})
      await run(3)
    }finally{client.release()}
  })
  it.each(['missing','stale','not_collected','source_unavailable'] as const)('fails closed when lowering with %s usage',async fault=>{
    const f=await fixture()
    if(fault!=='missing') await usage(f,fault==='not_collected'?{'users.limit':null}:{},fault==='stale'?new Date(now.getTime()-15*60000-1):now)
    if(fault==='source_unavailable') await pool.query("UPDATE usage_snapshots SET freshness='unavailable' WHERE tenant_id=$1",[f.tenant])
    await expect(change(f,{users:2})).rejects.toMatchObject({status:409,code:'usage_unavailable',field:'users.limit'})
  })
  it('raising quantities does not require usage; equal usage is allowed',async()=>{
    const raised=await fixture(),f=await fixture()
    expect((await change(raised,{users:20},'now')).agreement.status).toBe('issued')
    await usage(f,{'users.limit':2})
    expect((await change(f,{users:2})).agreement.status).toBe('issued')
  })
  it.each(['increased','stale'] as const)('judges %s usage when a drafted change is issued, and orders nothing',async fault=>{
    const f=await fixture()
    await usage(f)
    if(fault==='increased') await usage(f,{'users.limit':3},new Date(now.getTime()+1))
    else await pool.query("UPDATE usage_snapshots SET observed_at=now()-interval '16 minutes' WHERE tenant_id=$1",[f.tenant])
    await expect(change(f,{users:2})).rejects.toMatchObject({status:fault==='increased'?422:409,code:fault==='increased'?'downgrade_below_usage':'usage_unavailable'})
    expect((await desk.row('SELECT status FROM agreements WHERE customer_id=$1 ORDER BY version DESC',f.customer)).status).toBe('draft')
    expect((await pool.query('SELECT count(*)::int AS n FROM orders WHERE subscription_id=$1',[f.subscription])).rows[0].n).toBe(1)
    expect((await pool.query('SELECT target_revision_id FROM subscriptions WHERE id=$1',[f.subscription])).rows[0].target_revision_id).toBeNull()
  })
  async function gated(f:any,previous:any,target:any,over:any,withGates=true){
    if(withGates) await usage(f,over); else await recordUsage(pool,{tenant_id:f.tenant,observed_at:now,metrics:{...metrics,...over},source:'regression'})
    const client=await pool.connect()
    try{return await assertDowngradeFitsUsage(client,{tenant_id:f.tenant,subscription_id:f.subscription,previous,target,now})}finally{client.release()}
  }
  it('skips a limit whose app the target closes, even when a sibling gate stays open',async()=>{
    const f=await fixture()
    await gated(f,{'pmo.enabled':true,'meetings.enabled':true,'projects.max_projects':null},{'pmo.enabled':false,'meetings.enabled':true,'projects.max_projects':0},{'projects.max_projects':9})
  })
  it('checks a limit whose app reopens, even when the limit is not lowered',async()=>{
    const f=await fixture()
    await expect(gated(f,{'pmo.enabled':false,'projects.max_projects':0},{'pmo.enabled':true,'projects.max_projects':5},{'projects.max_projects':9})).rejects.toMatchObject({status:422,code:'downgrade_below_usage',field:'projects.max_projects'})
  })
  it('does not check a raised limit of an open app, and needs no usage for it',async()=>{
    const f=await fixture()
    await gated(f,{'pmo.enabled':true,'projects.max_projects':10},{'pmo.enabled':true,'projects.max_projects':20},{'projects.max_projects':25})
    const g=await fixture()
    const client=await pool.connect()
    try{await assertDowngradeFitsUsage(client,{tenant_id:g.tenant,subscription_id:g.subscription,previous:{'pmo.enabled':true,'projects.max_projects':10},target:{'pmo.enabled':true,'projects.max_projects':20},now})}finally{client.release()}
  })
  it('fails closed when a checked key has no stored gates',async()=>{
    const f=await fixture()
    await expect(gated(f,{'pmo.enabled':true,'projects.max_projects':10},{'pmo.enabled':true,'projects.max_projects':5},{'projects.max_projects':1},false)).rejects.toMatchObject({status:409,code:'usage_unavailable',field:'projects.max_projects'})
  })
  it('fails closed on a possible reopen when gates are missing',async()=>{
    const f=await fixture()
    await expect(gated(f,{'pmo.enabled':false,'projects.max_projects':0},{'pmo.enabled':true,'projects.max_projects':5},{'projects.max_projects':9},false)).rejects.toMatchObject({status:409,code:'usage_unavailable',field:'projects.max_projects'})
  })
  it('lets a pure limit raise with no boolean flip pass without gates',async()=>{
    const f=await fixture()
    await gated(f,{'pmo.enabled':true,'projects.max_projects':10},{'pmo.enabled':true,'projects.max_projects':20},{'projects.max_projects':25},false)
  })
})
