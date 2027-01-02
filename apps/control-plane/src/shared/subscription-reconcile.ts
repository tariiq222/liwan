import { randomUUID } from 'node:crypto'
import { z } from 'zod'
import type { Pool } from 'pg'
import { transaction } from '../db.js'
import { enqueueReconfigureJob } from './job-store.js'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { listBranches } from '../commercial/branches.js'
import { aiValuesCurrent, deliveredEntitlement } from '../commercial/ai-ledger.js'
import { sourceOf } from '../entitlements/source.js'

export type ObserveRunner = (input: {tenant_id:string;database:string;restore_id?:string;signal?:AbortSignal
  /** Refuse (`runtime_writer_present`) while any container of an effect still runs on the host, a stopped attempt's orphan included. */
  quiet?:true}) => Promise<{
  commercial_revision_id:string|null;commercial_digest:string|null;
  status:'active'|'suspended';suspension_reason?:'vendor'|'non_payment'|null;commercial_valid_until:string|null;
  branches:{branch_id:string;odoo_company_id:number|null;active:boolean}[]
  /** The tenant's current feature values, when the observation carries them (the Odoo observation does). */
  features?:Record<string,boolean|number|null>
  /** The installed modules and the revision of `commercial_valid_until`, when the observation carries them (the Odoo observation does). */
  modules?:string[]
  commercial_valid_until_revision?:number
  /** False for a tenant too old to store an expiry: its two values above are then always null and 0. */
  commercial_expiry_supported?:boolean
  trial_ends_at?:string|null
  post_trial_digest?:string|null
}>
export function fakeObserveRunner(result: Awaited<ReturnType<ObserveRunner>>): ObserveRunner {
  return async () => structuredClone(result)
}
export async function reconcileAfterRestore(pool: Pool, input: {tenant_id:string;runner:ObserveRunner;restore_id?:string;target?:{database:string;filestore:string;host:string}}): Promise<{ready:boolean;job_id?:string;reason?:string}> {
  // Billing retains its source-specific lifecycle and branch records; other sources restore only the seam's applied release.
  const source=await sourceOf(pool,input.tenant_id)
  const billing = !source || source === 'billing'
  const authorityQuery=billing ? `SELECT s.id,s.revision,st.source,st.status AS wanted_status,st.suspension_reason,st.applied_release_id,st.coverage_revision,s.applied_revision_id,
    jsonb_build_object('customer_id',s.customer_id,'entitlement',a.entitlement) AS snapshot,b.* FROM subscriptions s
    JOIN entitlement_state st ON st.control_tenant_id=s.tenant_id
    JOIN entitlement_releases a ON a.id=st.applied_release_id AND a.control_tenant_id=s.tenant_id
      AND a.source='billing' AND a.applied_at IS NOT NULL AND a.revision_id=s.applied_revision_id
    JOIN shared_registry_bindings b ON b.control_tenant_id=s.tenant_id WHERE s.tenant_id=$1` :
    `SELECT st.source,st.status AS wanted_status,st.suspension_reason,st.applied_release_id,st.coverage_revision,
      a.source AS release_source,a.control_tenant_id AS release_tenant,a.applied_at,a.revision_id AS applied_revision_id,
      jsonb_build_object('customer_id',c.id,'entitlement',a.entitlement) AS snapshot,b.*
    FROM entitlement_state st JOIN shared_registry_bindings b ON b.control_tenant_id=st.control_tenant_id
    LEFT JOIN entitlement_releases a ON a.id=st.applied_release_id
    LEFT JOIN customers c ON c.tenant_id=st.control_tenant_id WHERE st.control_tenant_id=$1`
  const found=await pool.query(authorityQuery,[input.tenant_id])
  if(!found.rowCount)return {ready:false,reason:'tenant_binding_mismatch'}
  const before=found.rows[0]
  if (before.source !== (source ?? 'billing')) return {ready:false,reason:'commercial_authority_changed'}
  const releaseRefusal = (row: typeof before): string | undefined => {
    if (!billing && row.release_source && row.release_source !== row.source) return 'commercial_reconcile_failed'
    if (!billing && (!row.applied_at || row.release_tenant !== input.tenant_id)) return 'applied_order_missing'
    if (row.wanted_status === 'ended') return 'tenant_ended'
  }
  const refusal = releaseRefusal(before)
  if (refusal) return { ready: false, reason: refusal }
  if(input.target && !input.restore_id)throw Error('shared_restore_approval_unavailable')
  if(input.target){
    const approval=await pool.query(`SELECT 1 FROM shared_restore_approvals a LEFT JOIN shared_jobs j ON j.payload->>'approvalId'=a.id::text WHERE (a.id=$1 OR j.id=$1) AND a.control_tenant_id=$2 AND a.target_database=$3`,[input.restore_id,input.tenant_id,input.target.database])
    if(!approval.rowCount || input.target.database!==input.target.filestore)throw Error('shared_restore_approval_unavailable')
  }
  const observed=await input.runner({tenant_id:input.tenant_id,database:input.target?.database??before.database_name,restore_id:input.restore_id})
  return transaction(pool,async client=>{
    // Source writers take their own record before the seam; preserve that lock order.
    if (source === 'billing_source') {
      const owner = await client.query('SELECT 1 FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR SHARE', [input.tenant_id])
      if (!owner.rowCount) return {ready:false,reason:'commercial_reconcile_failed'}
    }
    const current=await client.query(authorityQuery+(billing?' FOR UPDATE OF s,st':' FOR UPDATE OF st'),[input.tenant_id])
    const row=current.rows[0]
    const fences = ['id','revision','source','wanted_status','suspension_reason','applied_release_id','applied_revision_id','coverage_revision','registry_revision','tenant_id','database_name','filestore','host','enabled','retired']
    if(!row || fences.some(key => row[key] !== before[key]))
      return {ready:false,reason:'commercial_authority_changed'}
    const changedRefusal = releaseRefusal(row)
    if (changedRefusal) return {ready:false,reason:changedRefusal}

    // The exact source job carries the date derived by fulfillment/trial rules.
    // Non-billing writers advance the global coverage fence before a replacement applies.
    // Its pending/canceled job cannot replace the applied release's policy; the global fence is checked independently above.
    let expiry:string|null=null
    let fallback: Pick<SharedReconfigureJob['authority'], 'trial_ends_at' | 'post_trial_features' | 'post_trial_modules' | 'post_trial_digest' | 'excess_settle'> = billing ? {} : {trial_ends_at:null}
    if(Number(row.coverage_revision)>0){
      const source=await client.query(`SELECT payload->'authority' AS authority FROM shared_jobs
        WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure'
        AND COALESCE(payload->>'restore','false')='false'
        AND payload->'authority'->>'target_revision_id'=$2
        AND ($4::uuid IS NOT NULL OR payload->'authority'->>'commercial_valid_until_revision'=$3)
        AND ($4::uuid IS NULL OR payload->'authority'->>'order_id'=$4::text)
        AND (payload->'authority') ? 'commercial_valid_until' ORDER BY created_at DESC,id DESC LIMIT 1`,
      [input.tenant_id,row.applied_revision_id,String(row.coverage_revision),billing?null:row.applied_release_id])
      const policy = source.rows[0]?.authority as SharedReconfigureJob['authority'] | undefined
      const date=z.iso.date().nullable().safeParse(policy?.commercial_valid_until)
      if(!date.success || (!billing && (date.data !== null || policy?.trial_ends_at !== null)))return {ready:false,reason:'commercial_lifecycle_authority_unavailable'}
      expiry=date.data
      if (policy?.trial_ends_at !== undefined) {
        fallback = { trial_ends_at: policy.trial_ends_at, post_trial_features: policy.post_trial_features,
          post_trial_modules: policy.post_trial_modules, post_trial_digest: policy.post_trial_digest, excess_settle: policy.excess_settle }
      }
    }
    const status=row.wanted_status
    if(observed.status!==status || observed.commercial_valid_until!==expiry ||
      (status==='suspended' && observed.suspension_reason!==row.suspension_reason))
      return {ready:false,reason:'commercial_lifecycle_mismatch'}
    // A backup older than a top-up (or a refund) restores the revision but the AI values of its day: they are ledger values,
    // not part of the digest, so they are compared on their own.
    const aiCurrent=!observed.features || !row.snapshot.customer_id || await aiValuesCurrent(client,row.snapshot.customer_id,observed.features)
    const expired = fallback.trial_ends_at && Date.parse(fallback.trial_ends_at) <= Date.now()
    const expectedDigest = expired ? fallback.post_trial_digest : row.snapshot.entitlement.digest
    const sameTrial = fallback.trial_ends_at === undefined || (expired
      ? observed.trial_ends_at === null
      : (observed.trial_ends_at ?? null) === fallback.trial_ends_at && (fallback.trial_ends_at === null || observed.post_trial_digest === fallback.post_trial_digest))
    const sameRevision = observed.commercial_revision_id === row.applied_revision_id && observed.commercial_digest === expectedDigest
    if (sameRevision && sameTrial && aiCurrent) return {ready:true}
    // An older backup may carry the current revision and still need a fresh trial policy or AI balance.
    const aiOnly = sameRevision
    if(aiOnly){
      const outstanding=await client.query(`SELECT id FROM shared_jobs WHERE control_tenant_id=$1 AND state IN ('queued','running') AND payload->>'restore'='true'
        AND payload->>'restoreId'=$2 AND payload->'binding'->>'database'=$3 ORDER BY created_at LIMIT 1`,[input.tenant_id,input.restore_id??null,input.target?.database??row.database_name])
      if(outstanding.rowCount)return {ready:false,job_id:outstanding.rows[0].id as string}
    }
    const release=await client.query('SELECT id FROM entitlement_releases WHERE control_tenant_id=$1 AND revision_id=$2 AND source=$3 AND applied_at IS NOT NULL AND ($4::uuid IS NULL OR id=$4) ORDER BY created_at DESC,id DESC LIMIT 1',[input.tenant_id,row.applied_revision_id,row.source,billing?null:row.applied_release_id])
    if(!release.rowCount)return {ready:false,reason:'applied_order_missing'}
    const branches=billing ? await listBranches(client,row.id) : {items:[]}
    const entitlement=row.snapshot.entitlement
    const delivered=row.snapshot.customer_id ? await deliveredEntitlement(client,row.snapshot.customer_id,entitlement) : entitlement
    // An older backup can hold more users or storage than the current revision allows. A revision change settles that excess to
    // read-only (verify() then requires it settled) instead of refusing with downgrade_below_usage on every retry.
    const settleExcess=observed.commercial_revision_id!==row.applied_revision_id
    // The Liwan instance may set an application's limit below its use (billing-source/releases.ts), so its repair may too.
    const authority={...fallback,...(settleExcess?{excess_settle:true as const}:{}),...(row.source==='billing_source'?{accept_application_excess:true as const}:{}),order_id:release.rows[0].id,operation_id:randomUUID(),previous_revision_id:observed.commercial_revision_id,target_revision_id:row.applied_revision_id,
      entitlement:delivered,branches:{apply:branches.items.filter(b=>b.state==='active' && b.kind==='extra').map(b=>({branch_id:b.id,name:b.name})),archive:branches.items.filter(b=>b.state==='archived').map(b=>b.id)}}
    const job=await enqueueReconfigureJob(client,{schemaVersion:1,operation:'reconfigure',requestId:authority.operation_id,controlTenantId:input.tenant_id,host:input.target?.host??row.host,
      binding:{tenantId:row.tenant_id,database:input.target?.database??row.database_name,filestore:input.target?.filestore??row.filestore,registryRevision:Number(row.registry_revision)},authority,restore:true,restoreId:input.restore_id??release.rows[0].id},{unique:aiOnly})
    return {ready:false,job_id:job.id,...(['needs_intervention','verified'].includes(job.state)?{reason:'commercial_reconcile_failed'}:{})}
  })
}

/** Durable interrupted-effect recovery is handled by the reconfigure worker;
 * it preserves operation_id and observes before asking for any mutation permit. */
export async function recoverInterrupted(pool:Pool, options: {runner?: import('./subscription-reconfigure.js').SubscriptionRunner} = {}) {
  const {runSubscriptionReconfigure}=await import('./subscription-reconfigure.js')
  const rows=await pool.query(`SELECT id FROM shared_jobs WHERE payload->>'operation'='reconfigure'
    AND (payload->>'origin') IS DISTINCT FROM 'trial-end'
    AND ((state='running' AND lease_until<=clock_timestamp()) OR (state='needs_intervention' AND journal->>'stage'='started')) ORDER BY created_at`)
  const results=[]
  for(const row of rows.rows)results.push(await runSubscriptionReconfigure(pool,row.id,options.runner,true))
  return results
}
