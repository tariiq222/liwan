import { isCommercialEnrollmentActor, requireCommercialEnrollmentAuthority } from './commercial-enrollment-authority.js'
import { createHash, randomUUID } from 'node:crypto'
import { lstat } from 'node:fs/promises'
import type { Pool, PoolClient } from 'pg'
import { sharedOnboardingRequestSchema } from '@liwan/commercial-contracts'
import type { SharedJob } from '@liwan/commercial-contracts/shared'
import type { Config } from '../config.js'
import { transaction } from '../db.js'
import { logCode } from '../log-text.js'
import { loadSharedRuntimeConfig, type SharedRuntimeConfig } from './runtime-config.js'
import { foundingDigest, foundingPayloadSchema, type FoundingPayload } from './founding-payload.js'
import { publishRegistryMutation, recoverRegistry, resolveRegistryBinding, type RegistryActor } from './registry-store.js'
import { deriveSharedPolicy, enqueueSharedJob } from './job-store.js'
import { payloadDigest } from './provisioning.js'
import { actorHolds, actorLabel } from '../admin-auth/grants.js'

/** The audit action that records a reservation, and with it the reason its publication repeats. */
const RESERVED_ACTION='shared_onboarding.reserved'
export function onboardingIdentity(value:unknown,domainSuffix:string){
  const input=sharedOnboardingRequestSchema.parse(value)
  const hex=input.request_id.replaceAll('-','')
  return {tenantId:input.request_id,slug:`t${hex}`,database:`liwan_scratch_${hex}`,host:`${input.slug}.${domainSuffix}`,digest:createHash('sha256').update(JSON.stringify(input)).digest('hex')}
}
/** The administrator the Odoo effect creates. */
export function provisionAdmin(row:{admin_name:string;admin_login:string}){
  return {name:row.admin_name,login:row.admin_login}
}
export function assertOnboardingReplay(row:{issuer:string;actor_uid:number|string;request_digest:string},actor:RegistryActor,digest:string){
  if(row.issuer!==actor.issuer || Number(row.actor_uid)!==actor.actorUid)throw Error('shared_replay_forbidden')
  if(row.request_digest!==digest)throw Error('idempotency_conflict')
}
export async function requireOnboardingAuthority(client:PoolClient,actor:RegistryActor){
  if(isCommercialEnrollmentActor(actor)){await requireCommercialEnrollmentAuthority(client,actor);return}
  if(!await actorHolds(client,actor,['vendor.tenants.manage','vendor.operations.run'],true))throw Error('shared_onboarding_forbidden')
}
export async function sharedOnboardingEnabled(config:Config){
  if(!config.sharedRuntimeConfigPath || !config.tenantRegistryPath || process.env.LIWAN_TENANCY_MODE!=='shared')return false
  try{loadSharedRuntimeConfig(config.sharedRuntimeConfigPath);return true}catch{return false}
}
/** Only exact durable first-create identity can treat a disabled route as a worker target. */
export async function resolveProvisionTarget(client:PoolClient,controlTenantId:string,job:SharedJob){
  const target=await resolveRegistryBinding(client,controlTenantId)
  if(target.enabled)return target
  if(job.operation!=='provision')return target
  const row=await client.query(`SELECT 1 FROM shared_onboardings WHERE control_tenant_id=$1 AND request_id=$2 AND job_digest=$3
    AND tenant_slug=$4 AND database_name=$5 AND stage IN ('queued','verifying','needs_intervention') FOR SHARE`,[controlTenantId,job.requestId,payloadDigest(job),target.tenantId,target.database])
  return row.rowCount?{...target,enabled:true}:target
}
/** Queues the same provision job again, in the caller's transaction, which holds the job and proved that no attempt left anything on the host.
 * The journal goes back to `prepared` with its sequence, and the immutable event history stays as it is. */
export async function requeueProvision(client:PoolClient,jobId:string){
  await client.query("UPDATE shared_jobs SET state='queued',lease_until=NULL,journal=CASE WHEN journal IS NULL THEN NULL ELSE jsonb_set(journal,'{stage}','\"prepared\"') END WHERE id=$1",[jobId])
  await client.query("UPDATE shared_onboardings SET stage='queued',error_code=NULL,recheck_after=NULL WHERE job_id=$1 AND stage<>'active'",[jobId])
}
/** The address of a workspace whose buyer chose none. It comes from the request, so a retry asks for the same one. */
export const generatedWorkspaceSlug=(requestId:string)=>`w${requestId.replaceAll('-','').slice(0,12)}`
export type OnboardingReservation={tenantId:string;host:string;replay:boolean}
/** The first half of an onboarding, in the caller's transaction: the tenant, its address and the onboarding row, with the founding payload
 * frozen when one is given. It publishes and queues nothing. The caller checks the actor (`requireOnboardingAuthority`) in the same
 * transaction: a founded workspace has its authority only once the caller has bound it, so that check cannot be here. */
export async function reserveOnboarding(client:PoolClient,{runtime,actor,input:value,founding}:{runtime:Pick<SharedRuntimeConfig,'domainSuffix'>;actor:RegistryActor;input:unknown;founding?:FoundingPayload}):Promise<OnboardingReservation>{
  const input=sharedOnboardingRequestSchema.parse(value)
  const payload=founding===undefined?null:foundingPayloadSchema.parse(founding)
  const foundingSha256=payload&&foundingDigest(payload)
  const identity=onboardingIdentity(input,runtime.domainSuffix)
  await client.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))',[input.request_id])
  const existing=await client.query('SELECT issuer,actor_uid,request_digest,founding_sha256 FROM shared_onboardings WHERE request_id=$1 FOR UPDATE',[input.request_id])
  if(existing.rowCount){
    assertOnboardingReplay(existing.rows[0],actor,identity.digest)
    if(existing.rows[0].founding_sha256!==foundingSha256)throw Error('idempotency_conflict')
    return {tenantId:identity.tenantId,host:identity.host,replay:true}
  }
  const version=input.catalog_version, tier=input.catalog_tier
  const catalog=await client.query("SELECT solution FROM catalog_entries WHERE version=$1 AND status='published' FOR SHARE",[version])
  if(!catalog.rowCount)throw Error('published_catalog_missing')
  deriveSharedPolicy(catalog.rows[0].solution,tier)
  // The host label is the chosen slug, inserted active; the replay of a customer's own active row is accepted.
  // A taken, retired or other customer's slug stops the onboarding before anything is reserved. A slug with no
  // customer belongs to the onboarding that inserted it, so two ownerless requests never share one: `=` on a NULL
  // owner matches nothing, and the replay of that same request returned above before reaching this statement.
  const slug=await client.query(`INSERT INTO workspace_slugs(slug,customer_id,state) VALUES($1,(SELECT id FROM customers WHERE enrollment_request_id=$2),'active')
    ON CONFLICT(slug) DO UPDATE SET state='active' WHERE workspace_slugs.state='active' AND workspace_slugs.customer_id = excluded.customer_id`,[input.slug,input.request_id])
  if(!slug.rowCount)throw Error('workspace_slug_unavailable')
  await client.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,catalog_version,catalog_tier,operations_enabled,status) VALUES($1,$2,'saas','shared_managed',$3,$4,$5,true,'provisioning')",[identity.tenantId,input.name,`shared-${identity.slug}`,version,tier])
  await client.query('INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,founding,founding_sha256) VALUES($1,$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)',[input.request_id,actor.issuer,actor.actorUid,identity.digest,input.admin_name,input.admin_login,identity.host,identity.slug,identity.database,payload,foundingSha256])
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)',[randomUUID(),actorLabel(actor),RESERVED_ACTION,identity.tenantId,input.reason])
  return {tenantId:identity.tenantId,host:identity.host,replay:false}
}
/** What a failure is called in a log: our own code, or the class of any other error, whose text may quote the customer's data. */
export const failureCode=(error:unknown):string=>error instanceof Error && /^[a-z0-9_]{1,60}$/.test(error.message)?error.message:logCode(error)
/** The second half: publishes the disabled registry binding and queues the provision job of a reserved onboarding. It reads stored rows only
 * (the reason is the one its reservation was audited with), so any caller may resume it after a stop at any point. A step that fails leaves
 * `onboarding_pending` on the row and answers without a job; `failure` is its code, for the caller's log. */
export async function publishOnboarding(pool:Pool,config:Config,actor:RegistryActor,requestId:string){
  if(!config.tenantRegistryPath)throw Error('shared_adapter_unavailable')
  const stored=await pool.query(`SELECT o.control_tenant_id,o.host,o.tenant_slug,o.database_name,a.reason FROM shared_onboardings o
    JOIN audit_events a ON a.subject=o.control_tenant_id::text AND a.action=$2 WHERE o.request_id=$1`,[requestId,RESERVED_ACTION])
  if(!stored.rowCount)throw Error('shared_onboarding_missing')
  const {control_tenant_id:tenantId,host,tenant_slug:slug,database_name:database,reason}=stored.rows[0]
  let failure:string|null=null
  try{
    // Resume publication after a committed SQL snapshot; never repeat a physical effect.
    const pending=await lstat(`${config.tenantRegistryPath}.pending`).catch(()=>null)
    if(pending)await recoverRegistry(pool,config.tenantRegistryPath,actor,'Resume shared onboarding publication')
    const binding=await pool.query('SELECT 1 FROM shared_registry_bindings WHERE control_tenant_id=$1',[tenantId])
    if(!binding.rowCount){
      const state=await pool.query('SELECT revision::float8 AS revision FROM shared_registry_state WHERE singleton=true')
      await publishRegistryMutation(pool,config.tenantRegistryPath,actor,{controlTenantId:tenantId,expectedSnapshotRevision:state.rows[0].revision,target:{host,tenantId:slug,database,filestore:database,enabled:false,registryRevision:1},reason})
    }
    const existingJob=await pool.query('SELECT job_id FROM shared_onboardings WHERE request_id=$1',[requestId])
    if(!existingJob.rows[0].job_id)await enqueueSharedJob(pool,tenantId,actor,{schemaVersion:1,operation:'provision',requestId},reason)
  }catch(error){
    failure=failureCode(error)
    await pool.query("UPDATE shared_onboardings SET error_code='onboarding_pending' WHERE request_id=$1 AND stage<>'active'",[requestId])
  }
  const progress=await sharedProvisioningProgress(pool,tenantId)
  return {tenant_id:progress.tenant_id,job_id:progress.job_id,status:progress.status,host:progress.host,failure}
}
export async function onboardSharedTenant(pool:Pool,config:Config,actor:RegistryActor,value:unknown){
  const input=sharedOnboardingRequestSchema.parse(value)
  if(!await sharedOnboardingEnabled(config))throw Error('shared_adapter_unavailable')
  const runtime=loadSharedRuntimeConfig(config.sharedRuntimeConfigPath!)
  const {replay}=await transaction(pool,async client=>{
    await requireOnboardingAuthority(client,actor)
    return reserveOnboarding(client,{runtime,actor,input})
  })
  const {failure,...published}=await publishOnboarding(pool,config,actor,input.request_id)
  if(failure)console.error('[control-plane] onboarding %s is not queued yet: %s',input.request_id,failure)
  return {...published,replay}
}
export type OnboardingStage='reserved'|'queued'|'verifying'|'activating'|'active'|'needs_intervention'
/** How far a founded workspace is; `needs_intervention` also when only its job is quarantined. Null: the tenant was not founded. */
export async function foundedStageOf(client:Pick<PoolClient,'query'>,tenantId:string):Promise<OnboardingStage|null>{
  const row=await client.query(`SELECT CASE WHEN ${quarantinedOnboardingSql('o','j')} THEN 'needs_intervention' ELSE o.stage END AS stage
    FROM shared_onboardings o LEFT JOIN shared_jobs j ON j.id=o.job_id WHERE o.control_tenant_id=$1 AND o.founding_sha256 IS NOT NULL`,[tenantId])
  return row.rows[0]?.stage??null
}
/** The founding names (never a value) Odoo left out of a founded workspace; empty when it took them all, null until the build is verified.
 * They have no column of their own: the effect repeats them in every observation, and the worker, or an operator's recovery, stores the one
 * that verified the job as the evidence of the job's `verified` event. */
export async function foundingSkippedOf(client:Pick<PoolClient,'query'>,tenantId:string):Promise<string[]|null>{
  const row=await client.query(`SELECT e.evidence#>'{observation,foundingSkipped}' AS skipped FROM shared_onboardings o
    JOIN shared_job_events e ON e.job_id=o.job_id AND e.stage='verified' WHERE o.control_tenant_id=$1 AND o.founding_sha256 IS NOT NULL ORDER BY e.sequence DESC LIMIT 1`,[tenantId])
  return row.rows[0]?.skipped??null
}
/** The onboarding row's own quarantine, over the onboarding alias: the readiness recheck writes it with the tenant status
 * because the verified job's receipt is immutable, so it is the only record of that refusal. */
export const onboardingStageQuarantineSql = (onboarding: string) => `${onboarding}.stage='needs_intervention'`
/** The quarantined shared job an onboarding points at, over the job alias: it never verifies by itself either. */
export const sharedJobQuarantineSql = (job: string) => `${job}.state='needs_intervention'`
/** One definition of a quarantined onboarding for every reader: the onboarding row's quarantine or its job's, over the
 * onboarding alias and the job alias of its left join (a reserved onboarding has no job yet). Either side parks the
 * workspace, so no reader may treat it as still in progress. */
export const quarantinedOnboardingSql = (onboarding: string, job: string) =>
  `(${onboardingStageQuarantineSql(onboarding)} OR ${sharedJobQuarantineSql(job)})`
export async function sharedProvisioningProgress(pool:Pool,id:string){
  const result=await pool.query(`SELECT o.control_tenant_id AS tenant_id,o.job_id,CASE WHEN j.state='needs_intervention' THEN 'needs_intervention' ELSE t.status END AS status,o.host,o.admin_login,
    CASE WHEN j.state='needs_intervention' THEN 'needs_intervention' ELSE o.stage END AS stage,
    CASE WHEN j.state='needs_intervention' THEN 'provision_needs_intervention' ELSE o.error_code END AS error_code
    FROM shared_onboardings o JOIN tenants t ON t.id=o.control_tenant_id LEFT JOIN shared_jobs j ON j.id=o.job_id WHERE o.control_tenant_id=$1`,[id])
  if(!result.rowCount)throw Error('shared_onboarding_missing')
  return result.rows[0] as {tenant_id:string;job_id:string|null;status:string;host:string;admin_login:string;stage:string;error_code:string|null}
}
