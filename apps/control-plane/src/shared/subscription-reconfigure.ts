import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { sharedReconfigureJobSchema, type SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { transaction } from '../db.js'
import type { SubscriptionReceipt } from '../commercial/fulfillment.js'
import { pushTrialEndIfStale } from '../commercial/trial-checkout.js'
import { deliveredEntitlement, observeTenantNext, pushAiIfStale } from '../commercial/ai-ledger.js'
import { latestPublishedRelease } from '../commercial/catalog-releases.js'
import { PRE_WRITE_REFUSALS } from './commercial-recovery.js'
import { assertReleaseAuthority } from '../entitlements/authority.js'
import { releaseSink } from '../entitlements/providers.js'
import { completeRequiredFeatures } from '../entitlements/required-features.js'
import { appliedRevision, customerOfTenant, markApplied, releaseOf } from '../entitlements/store.js'
import { hasHeavyJobCapacity, findBlockingJob, lockTenantJobs, reconfigureJobIdentity } from './job-store.js'
import { auditQuarantine, logQuarantine, quarantineCode } from './job-quarantine.js'
import type { ObserveRunner } from './subscription-reconcile.js'

export type SubscriptionRunner = (input: {job:SharedReconfigureJob;action:'observe'|'reconfigure';attemptId:string;fence:number;assertOwned:()=>Promise<void>
  /** Called before the tenant is allowed to change anything: whatever stops the run after it, the run may have written. */
  onMutationPermit:()=>void}) => Promise<unknown>
export interface SubscriptionAdapter {
  subscriptionRunner?: SubscriptionRunner
  observeSubscription?: ObserveRunner
  /** Isolated restore topology only. A source observer must never be substituted. */
  observeRestoreSubscription?: ObserveRunner
  observeUsage?: import('../commercial/usage-collector.js').UsageObserveRunner
}
/** What an AI push that a newer revision overtook records instead of a tenant receipt. */
type SupersededReceipt = Partial<SubscriptionReceipt> & { superseded: true; applied_revision_id: string | null }
async function assertCurrentBinding(client:PoolClient,job:SharedReconfigureJob) {
  const binding=await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 AND enabled=true FOR SHARE',[job.controlTenantId])
  const b=binding.rows[0]
  if(!b || b.database_name!==job.binding.database || b.tenant_id!==job.binding.tenantId || Number(b.registry_revision)!==job.binding.registryRevision || b.host!==job.host)throw Error('tenant_binding_mismatch')
}
/**
 * The job with the live AI keys of the customer's ledger and settings, read at execution time instead of when it was
 * queued. A restore job gets them too: its stored payload (and so its identity digest) is untouched, only what the
 * runner is handed changes.
 */
async function withLiveAiFeatures(client:PoolClient,job:SharedReconfigureJob):Promise<SharedReconfigureJob> {
  const customer=await customerOfTenant(client,job.controlTenantId)
  if(!customer)return job
  const authority = { ...job.authority, entitlement: await deliveredEntitlement(client, customer, job.authority.entitlement) }
  if (authority.post_trial_features) {
    authority.post_trial_features = (await deliveredEntitlement(client, customer, { features: authority.post_trial_features })).features
  }
  if (authority.ai_push) {
    const fallback = (await client.query(`SELECT payload->'authority' AS authority FROM shared_jobs
      WHERE control_tenant_id=$1 AND state='verified' AND COALESCE(payload->>'restore','false')='false'
        AND payload->'authority'->>'target_revision_id'=$2 AND (payload->'authority') ? 'trial_ends_at'
      ORDER BY (payload->'authority'->>'commercial_valid_until_revision')::bigint DESC NULLS LAST,created_at DESC,id DESC LIMIT 1`,
    [job.controlTenantId, authority.target_revision_id])).rows[0]?.authority
    if (fallback?.post_trial_digest && fallback.trial_ends_at && Date.parse(fallback.trial_ends_at) <= Date.now())
      authority.ai_expected_post_trial_digest = fallback.post_trial_digest
  }
  return { ...job, authority }
}
/**
 * The job as the tenant accepts it: both feature maps completed with what the latest published release requires. Like the
 * live AI keys it changes only what the runner is handed: the stored payload and the entitlement digests, which name the
 * revision and not the map, stay as they are. An AI push is left alone: the tenant takes its three AI values and nothing else.
 */
async function withRequiredFeatures(client:PoolClient,job:SharedReconfigureJob):Promise<SharedReconfigureJob> {
  const {authority}=job
  if(authority.ai_push)return job
  const applications=(await latestPublishedRelease(client))?.applications??[]
  return {...job,authority:{...authority,
    entitlement:{...authority.entitlement,features:completeRequiredFeatures(authority.entitlement.features,applications)},
    ...(authority.post_trial_features?{post_trial_features:completeRequiredFeatures(authority.post_trial_features,applications)}:{})}}
}
/** The job's release may still be delivered (entitlements/authority.ts), to the binding it names or the approved restore target. */
export async function assertReconfigureAuthority(client:PoolClient,job:SharedReconfigureJob) {
  await assertReleaseAuthority(client,job)
  if(job.restore){
    const approved=await client.query(`SELECT 1 FROM shared_restore_approvals a LEFT JOIN shared_jobs j ON j.payload->>'approvalId'=a.id::text
      WHERE (a.id=$1 OR j.id=$1) AND a.control_tenant_id=$2 AND a.target_database=$3`,[job.restoreId,job.controlTenantId,job.binding.database])
    if(!approved.rowCount)throw Error('shared_restore_approval_unavailable')
  }else{
    await assertCurrentBinding(client,job)
  }
}

export async function runSubscriptionReconfigure(pool:Pool,id:string,runner?:SubscriptionRunner,recover=false) {
  if(!runner)throw Error('shared_adapter_unavailable')
  const claim=await transaction(pool,async client=>{
    const found=await client.query('SELECT * FROM shared_jobs WHERE id=$1 FOR UPDATE',[id])
    const row=found.rows[0]
    if(!row || (!recover && row.state!=='queued') || (recover && !(row.state==='needs_intervention' || (row.state==='running' && new Date(row.lease_until).getTime()<=Date.now()))))throw Error('shared_job_not_claimable')
    const queuedJob=sharedReconfigureJobSchema.parse(row.payload)
    if(row.payload_digest!==reconfigureJobIdentity(queuedJob).digest)throw Error('shared_job_identity_corrupt')
    const job=queuedJob
    await lockTenantJobs(client,job.controlTenantId)
    if(!await hasHeavyJobCapacity(client,id))return null
    if(await findBlockingJob(client,job.controlTenantId,{id,aiPush:Boolean(job.authority.ai_push)}))throw Error('shared_reconciliation_required')
    if(job.authority.ai_push){
      // The customer is read without a lock: this transaction holds the tenant's job lock, and a payment or a pack credit
      // locks the customer row before it asks for that lock, so a row lock here could deadlock with it. The link needs none:
      // it is written once (from NULL) and never moves.
      if(!await customerOfTenant(client,job.controlTenantId)){
        // No customer owns the tenant, so there is no balance to deliver: a push that cannot be applied must not look done.
        // It ends `failed` (which does not block the tenant), is logged, and shows on the operation feed.
        const code='ai_push_no_customer'
        console.error('[control-plane] AI balance push %s for tenant %s cannot be delivered: %s',id,job.controlTenantId,code)
        await client.query("UPDATE shared_jobs SET state='failed',lease_until=NULL,journal=$2 WHERE id=$1",[id,{stage:'failed',operation_id:job.authority.operation_id,error_code:code}])
        return {failed:code}
      }
      // A newer revision applied after this push was queued: that delivery read the live values itself and its completion
      // check (or the sweep) corrects anything newer, so this push is superseded and completes without touching the tenant.
      const applied=await appliedRevision(client,job.controlTenantId)
      if(applied!==job.authority.target_revision_id){
        const receipt:SupersededReceipt={superseded:true,applied_revision_id:applied}
        await client.query("UPDATE shared_jobs SET state='verified',receipt=$2,lease_until=NULL,journal=$3 WHERE id=$1",[id,receipt,{stage:'verified',operation_id:job.authority.operation_id,superseded:true}])
        return {superseded:receipt}
      }
    }
    const release=await releaseOf(client,job.authority.order_id)
    const live=await withLiveAiFeatures(client,job)
    const attemptId=randomUUID(),fence=Number(row.fence)+1
    if(!Number.isSafeInteger(fence))throw Error('shared_fence_invalid')
    await client.query("UPDATE shared_jobs SET state='running',attempt_id=$2,fence=$3,lease_until=clock_timestamp()+interval '120 seconds' WHERE id=$1",[id,attemptId,fence])
    return {job:live,attemptId,fence,sink:release&&releaseSink(release.source)}
  })
  if(!claim)return {state:'contended',reason:'one_off_capacity'}
  if('failed' in claim)throw Error(claim.failed)
  if('superseded' in claim)return {state:'verified',receipt:claim.superseded}
  const owned=async <T>(action:(client:PoolClient)=>Promise<T>)=>transaction(pool,async client=>{
    const current=await client.query("SELECT 1 FROM shared_jobs WHERE id=$1 AND attempt_id=$2 AND fence=$3 AND state='running' AND lease_until>clock_timestamp() FOR UPDATE",[id,claim.attemptId,claim.fence])
    if(!current.rowCount)throw Error('shared_lease_lost')
    await assertReconfigureAuthority(client,claim.job)
    return action(client)
  })
  const assertOwned=()=>owned(async client=>{await client.query("UPDATE shared_jobs SET lease_until=clock_timestamp()+interval '120 seconds' WHERE id=$1",[id])})
  let mayHaveWritten = false
  try {
    await assertOwned()
    const job=await owned(async client=>{
      const complete=await withRequiredFeatures(client,claim.job)
      await client.query(`UPDATE shared_jobs SET journal=$2::jsonb || jsonb_build_object('may_have_written',
        COALESCE(journal->>'may_have_written'='true' OR journal->>'stage'='started',false)) WHERE id=$1`,
      [id,{stage:'started',operation_id:claim.job.authority.operation_id,attemptId:claim.attemptId}])
      if(!claim.job.restore && !claim.job.authority.ai_push)await claim.sink?.started(client,claim.job.authority.order_id)
      return complete
    })
    // Python always observes first. Same immutable operation_id returns the
    // existing receipt after a crash; it never duplicates modules/branches.
    const receipt=await runner({...claim,job,action:'reconfigure',assertOwned,onMutationPermit:()=>{mayHaveWritten=true}}) as SubscriptionReceipt
    mayHaveWritten = true
    await assertOwned()
    const authority = claim.job.authority
    const digest = receipt.observed_entitlement_digest
    const cutoffPassed = authority.trial_ends_at && Date.parse(authority.trial_ends_at) <= Date.parse(receipt.observed_at)
    const expected = cutoffPassed ? authority.post_trial_digest : authority.entitlement.digest
    const aiFallback = authority.ai_push && digest === authority.ai_expected_post_trial_digest
    if(receipt.order_id!==authority.order_id || receipt.database!==claim.job.binding.database || receipt.target_revision_id!==authority.target_revision_id
      || (digest!==expected && !aiFallback)) throw Error('observed_mismatch')
    if(!claim.job.restore && !authority.ai_push)await claim.sink?.applied(pool,{releaseId:authority.order_id,receipt,verifiedDigest:digest})
    if(!claim.job.restore && !authority.ai_push) {
      const support = receipt as {commercial_expiry_supported?: boolean; post_trial_supported?: boolean; excess_supported?: boolean}
      await pool.query(`UPDATE tenants SET commercial_expiry_supported=COALESCE($2,commercial_expiry_supported),
        post_trial_supported=COALESCE($3,post_trial_supported),excess_supported=COALESCE($4,excess_supported) WHERE id=$1`,
      [claim.job.controlTenantId, support.commercial_expiry_supported, support.post_trial_supported, support.excess_supported])
    }
    // The source recorded the receipt; completion checks ownership separately and records the release applied with it.
    await transaction(pool,async client=>{
      const done=await client.query("UPDATE shared_jobs SET state='verified',receipt=$4,lease_until=NULL,journal=$5 WHERE id=$1 AND attempt_id=$2 AND fence=$3 AND state='running' AND lease_until>clock_timestamp() RETURNING id",[id,claim.attemptId,claim.fence,receipt,{stage:'verified',operation_id:claim.job.authority.operation_id}])
      if(!done.rowCount)throw Error('shared_lease_lost')
      if(!claim.job.restore && !authority.ai_push)await markApplied(client,authority.order_id)
      // Values read at claim time may have changed while the job ran: the delivered AI values are checked against the
      // live ones here, in the completing transaction, and a push follows when they differ.
      if(!claim.job.restore){
        const customer=await customerOfTenant(client,claim.job.controlTenantId)
        if(customer)await pushAiIfStale(client,customer,claim.job.authority.entitlement.features)
        if(!authority.ai_push)await pushTrialEndIfStale(client,authority)
      }
    })
    return {state:'verified',receipt}
  }catch(error){
    const code=error instanceof Error?error.message:'shared_effect_unverified'
    if(code!=='shared_lease_lost'){
      await transaction(pool,async client=>{
        // An AI push changes no release and the next delivery re-sends the same values, so its failure is closed as `failed`:
        // unlike needs_intervention it does not block the tenant's other deliveries. It stays on the operation feed, and is logged.
        const terminal=claim.job.authority.ai_push?'failed':'needs_intervention'
        if(claim.job.authority.ai_push)console.error('[control-plane] AI balance push %s for tenant %s failed: %s',id,claim.job.controlTenantId,code)
        if(claim.job.authority.ai_push)await observeTenantNext(client,claim.job.controlTenantId)
        // The journal keeps what earlier attempts left: a refusal of this one says nothing about theirs, also when it came before this one's `started`.
        const refused=await client.query(`UPDATE shared_jobs SET state=$5,lease_until=NULL,
          journal=$4::jsonb || jsonb_build_object('may_have_written',$6::boolean
            OR COALESCE(journal->>'may_have_written'='true' OR (journal->>'stage'='started' AND journal->>'attemptId' IS DISTINCT FROM $2::text),false))
          WHERE id=$1 AND attempt_id=$2 AND fence=$3 AND state='running' AND lease_until>clock_timestamp() RETURNING id`,
        [id,claim.attemptId,claim.fence,{stage:terminal,operation_id:claim.job.authority.operation_id,error_code:code},terminal,mayHaveWritten || !PRE_WRITE_REFUSALS.includes(code)])
        if(!refused.rowCount)throw Error('shared_lease_lost')
        if(!claim.job.authority.ai_push)await auditQuarantine(client,id,'reconfigure',quarantineCode(error))
        if(!claim.job.restore && !claim.job.authority.ai_push)await claim.sink?.failed(client,{releaseId:claim.job.authority.order_id,code})
        if(!claim.job.restore && code==='tenant_upgrade_required'){
          await client.query('UPDATE tenants SET commercial_expiry_supported=false WHERE id=$1',[claim.job.controlTenantId])
        }
      })
      if(!claim.job.authority.ai_push)logQuarantine(id,quarantineCode(error))
    }
    throw error
  }
}
