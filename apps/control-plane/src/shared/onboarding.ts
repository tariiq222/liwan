import { isCommercialEnrollmentActor, requireCommercialEnrollmentAuthority } from './commercial-enrollment-authority.js'
import { createHash, randomUUID } from 'node:crypto'
import { lstat } from 'node:fs/promises'
import type { Pool, PoolClient } from 'pg'
import { sharedOnboardingRequestSchema } from '@liwan/commercial-contracts'
import type { SharedJob } from '@liwan/commercial-contracts/shared'
import type { Config } from '../config.js'
import { transaction } from '../db.js'
import { loadSharedRuntimeConfig } from './runtime-config.js'
import { publishRegistryMutation, recoverRegistry, resolveRegistryBinding, type RegistryActor } from './registry-store.js'
import { deriveSharedPolicy, enqueueSharedJob } from './job-store.js'
import { payloadDigest } from './provisioning.js'
import { actorHolds, actorLabel } from '../admin-auth/grants.js'

export function onboardingIdentity(value:unknown,domainSuffix:string){
  const input=sharedOnboardingRequestSchema.parse(value)
  const hex=input.request_id.replaceAll('-','')
  return {tenantId:input.request_id,slug:`t${hex}`,database:`liwan_scratch_${hex}`,host:`${input.slug}.${domainSuffix}`,digest:createHash('sha256').update(JSON.stringify(input)).digest('hex')}
}
/** The administrator the Odoo effect creates; the mobile is sent only when the sign-up verified one. */
export function provisionAdmin(row:{admin_name:string;admin_login:string;admin_mobile?:string|null}){
  return {name:row.admin_name,login:row.admin_login,...(row.admin_mobile?{mobile:row.admin_mobile}:{})}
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
export async function onboardSharedTenant(pool:Pool,config:Config,actor:RegistryActor,value:unknown){
  const input=sharedOnboardingRequestSchema.parse(value)
  if(!await sharedOnboardingEnabled(config))throw Error('shared_adapter_unavailable')
  const runtime=loadSharedRuntimeConfig(config.sharedRuntimeConfigPath!)
  const identity=onboardingIdentity(input,runtime.domainSuffix)
  const replay=await transaction(pool,async client=>{
    await requireOnboardingAuthority(client,actor)
    await client.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))',[input.request_id])
    const existing=await client.query('SELECT * FROM shared_onboardings WHERE request_id=$1 FOR UPDATE',[input.request_id])
    if(existing.rowCount){assertOnboardingReplay(existing.rows[0],actor,identity.digest);return true}
    const version=input.catalog_version, tier=input.catalog_tier
    const catalog=await client.query("SELECT solution FROM catalog_entries WHERE version=$1 AND status='published' FOR SHARE",[version])
    if(!catalog.rowCount)throw Error('published_catalog_missing')
    deriveSharedPolicy(catalog.rows[0].solution,tier)
    // The host label is the chosen slug: a self-signup's held row turns active, a new one (team company) is inserted active.
    // A taken, retired or other customer's slug stops the onboarding before anything is reserved. A slug with no
    // customer belongs to the onboarding that inserted it, so two ownerless requests never share one: `=` on a NULL
    // owner matches nothing, and the replay of that same request returned above before reaching this statement.
    const slug=await client.query(`INSERT INTO workspace_slugs(slug,customer_id,state) VALUES($1,(SELECT id FROM customers WHERE enrollment_request_id=$2),'active')
      ON CONFLICT(slug) DO UPDATE SET state='active' WHERE workspace_slugs.state IN ('held','active') AND workspace_slugs.customer_id = excluded.customer_id`,[input.slug,input.request_id])
    if(!slug.rowCount)throw Error('workspace_slug_unavailable')
    await client.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,catalog_version,catalog_tier,operations_enabled,status) VALUES($1,$2,'saas','shared_managed',$3,$4,$5,true,'provisioning')",[identity.tenantId,input.name,`shared-${identity.slug}`,version,tier])
    await client.query('INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,admin_mobile,host,tenant_slug,database_name) VALUES($1,$1,$2,$3,$4,$5,$6,$7,$8,$9,$10)',[input.request_id,actor.issuer,actor.actorUid,identity.digest,input.admin_name,input.admin_login,input.admin_mobile??null,identity.host,identity.slug,identity.database])
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)',[randomUUID(),actorLabel(actor),'shared_onboarding.reserved',identity.tenantId,input.reason])
    return false
  })
  try{
    // Resume publication after a committed SQL snapshot; never repeat a physical effect.
    const pending=await lstat(`${config.tenantRegistryPath}.pending`).catch(()=>null)
    if(pending)await recoverRegistry(pool,config.tenantRegistryPath!,actor,'Resume shared onboarding publication')
    const binding=await pool.query('SELECT 1 FROM shared_registry_bindings WHERE control_tenant_id=$1',[identity.tenantId])
    if(!binding.rowCount){
      const state=await pool.query('SELECT revision::float8 AS revision FROM shared_registry_state WHERE singleton=true')
      await publishRegistryMutation(pool,config.tenantRegistryPath!,actor,{controlTenantId:identity.tenantId,expectedSnapshotRevision:state.rows[0].revision,target:{host:identity.host,tenantId:identity.slug,database:identity.database,filestore:identity.database,enabled:false,registryRevision:1},reason:input.reason})
    }
    const existingJob=await pool.query('SELECT job_id FROM shared_onboardings WHERE request_id=$1',[input.request_id])
    if(!existingJob.rows[0].job_id)await enqueueSharedJob(pool,identity.tenantId,actor,{schemaVersion:1,operation:'provision',requestId:input.request_id},input.reason)
    const progress=await sharedProvisioningProgress(pool,identity.tenantId)
    return {tenant_id:progress.tenant_id,job_id:progress.job_id,status:progress.status,host:progress.host,replay}
  }catch{
    await pool.query("UPDATE shared_onboardings SET error_code='onboarding_pending' WHERE request_id=$1 AND stage<>'active'",[input.request_id])
    const progress=await sharedProvisioningProgress(pool,identity.tenantId)
    return {tenant_id:progress.tenant_id,job_id:progress.job_id,status:progress.status,host:progress.host,replay}
  }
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
