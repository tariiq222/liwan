import {createHash,randomUUID} from 'node:crypto'
import {readFile,readdir,stat,mkdir,rename,chmod,unlink,open,lstat} from 'node:fs/promises'
import {dirname,join} from 'node:path'
import type {Pool,PoolClient} from 'pg'
import {z} from 'zod'
import {tenantBindingSchema,sharedJobSchema,sharedReconfigureJobSchema,type SharedJob,type TenantBinding,sharedReceiptSchema} from '@liwan/commercial-contracts/shared'
import {sharedRestoreApprovalRequestSchema} from '@liwan/commercial-contracts'
import {isTransientDatabaseError,transaction} from '../db.js'
import {requireJobAuthority} from './job-store.js'
import {REGISTRY_DIR_MODE,REGISTRY_FILE_MODE,withPublicationLockInExistingDirectory} from './registry-publisher.js'
import {REGISTRY_ADVISORY_LOCK,resolveRegistryBinding,registryTargetSchema,type RegistryActor} from './registry-store.js'
import {assertSameBinding,businessKey,payloadDigest} from './provisioning.js'
import {assertNoSymlink,type SharedRuntimeConfig} from './runtime-config.js'
import {prepareCommercialRestorePublication,revalidateCommercialRestorePublication,type CommercialRestoreRunner} from './shared-backup.js'
import {RegistryError} from './registry-store.js'
import { actorHolds, actorLabel } from '../admin-auth/grants.js'

const hash=z.string().regex(/^[a-f0-9]{64}$/)
/** The one backup manifest (`deploy/backup/manifest.py`, `BackupManifest`): the HMAC-authenticated record beside the
 * ciphertext. A console artifact is a `candidate` of one database snapshot plus every object that snapshot
 * references. The control plane holds no key, so it cannot check `authentication_tag`; the effect does in `observe`. */
export const manifestSchema=z.strictObject({
 format:z.literal('odoo-pg-bucket-v4'),tenant:tenantBindingSchema.shape.tenantId,kind:z.literal('candidate'),
 captured_at:z.string().regex(/^\d{4}-\d{2}-\d{2}T\d{6}Z$/),
 plaintext_sha256:hash,ciphertext_sha256:hash,plaintext_bytes:z.number().int().positive(),ciphertext_bytes:z.number().int().positive(),
 database_sha256:hash,contents_sha256:hash,contents_object_count:z.number().int().nonnegative(),contents_object_bytes:z.number().int().nonnegative(),
 attachment_count:z.number().int().nonnegative(),database_bytes:z.number().int().nonnegative(),
 key_id:z.string().regex(/^[a-z0-9_-]{1,32}$/),cipher:z.literal('aes-256-cbc-pbkdf2'),consistency:z.literal('SNAPSHOT'),authentication_tag:hash,
})
/** The formats of earlier releases (`RETIRED_FORMATS` of the same file): such a backup needs the release that wrote it. */
const RETIRED_FORMATS=['odoo-pg-bucket-v2','odoo-pg-bucket-v3']
/** What the effect reserved before the capture: the job it ran for and the images it captured from. */
const reservationSchema=z.strictObject({digest:hash,attemptId:z.uuid(),
 sourceImageId:z.string().regex(/^sha256:[a-f0-9]{64}$/),postgresImageId:z.string().regex(/^sha256:[a-f0-9]{64}$/)})
/** The artifact must be the one this job's effect wrote for this tenant: the manifest names the tenant, and the
 * reservation beside the store names the job's payload digest. */
export function validateRealBackupManifest(artifact:{manifest:unknown;reservation:unknown},expected:{binding:TenantBinding;payloadDigest:string}){
 if(RETIRED_FORMATS.includes(String((artifact.manifest as {format?:unknown}|null)?.format)))throw Error('backup_format_retired')
 const manifest=manifestSchema.parse(artifact.manifest),reservation=reservationSchema.parse(artifact.reservation)
 if(manifest.tenant!==expected.binding.tenantId || reservation.digest!==expected.payloadDigest)throw Error('shared_artifact_mismatch')
 return manifest
}
export function realRestoreHost(approvalId:string,suffix:string){
 z.uuid().parse(approvalId);z.string().regex(/^[a-z0-9-]+(?:\.[a-z0-9-]+)+$/).parse(suffix)
 return `r${approvalId.replaceAll('-','')}.restore.${suffix}`
}
const MAX_MANIFEST_BYTES=64*1024
async function readSmallJson(path:string){
 assertNoSymlink(path)
 if((await stat(path)).size>MAX_MANIFEST_BYTES)throw Error('shared_artifact_invalid')
 const bytes=await readFile(path)
 return {value:JSON.parse(bytes.toString('utf8')) as unknown,sha256:createHash('sha256').update(bytes).digest('hex')}
}
/** The single artifact of one console backup: `backups/<id>/store/<tenantId>/candidate/<stamp>/manifest.json`, in the
 * per-backup store the effect captured into, and the reservation beside that store. */
async function readManifest(runtime:SharedRuntimeConfig,backupId:string,tenantId:string){
 z.uuid().parse(backupId);tenantBindingSchema.shape.tenantId.parse(tenantId)
 const directory=join(runtime.stateDir,'backups',backupId),captures=join(directory,'store',tenantId,'candidate')
 assertNoSymlink(captures)
 const stamps=await readdir(captures)
 if(stamps.length!==1)throw Error('shared_artifact_invalid')
 const manifest=await readSmallJson(join(captures,stamps[0]!,'manifest.json'))
 if((manifest.value as {captured_at?:unknown}|null)?.captured_at!==stamps[0])throw Error('shared_artifact_invalid')
 const reservation=await readSmallJson(join(directory,'reservation.json'))
 return {directory,manifest:manifest.value,reservation:reservation.value,sha256:manifest.sha256}
}
export async function recordOdooBackup(pool:Pool,runtime:SharedRuntimeConfig,job:SharedJob,claim:{attemptId:string;fence:number;assertOwned:()=>Promise<void>}){
 if(job.operation!=='backup')throw Error('unexpected_job')
 const stored=await readManifest(runtime,job.requestId,job.binding.tenantId)
 await claim.assertOwned()
 return transaction(pool,async client=>{
  const rows=await client.query('SELECT id,control_tenant_id,issuer,actor_uid FROM shared_jobs WHERE business_key=$1 AND payload_digest=$2 AND state=\'running\' AND lease_until>clock_timestamp() AND attempt_id=$3 AND fence=$4 FOR UPDATE',[businessKey(job),payloadDigest(job),claim.attemptId,claim.fence])
  if(rows.rowCount!==1)throw Error('shared_lease_lost')
  const row=rows.rows[0];await requireJobAuthority(client,row.control_tenant_id,{issuer:row.issuer,actorUid:Number(row.actor_uid)})
  const manifest=validateRealBackupManifest(stored,{binding:job.binding,payloadDigest:payloadDigest(job)})
  await client.query(`INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by)
   VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,'verified',$10)`,[job.requestId,row.control_tenant_id,job.binding.tenantId,job.binding.database,job.binding.filestore,manifest,manifest.database_sha256,manifest.contents_sha256,stored.directory,actorLabel({issuer:row.issuer,actorUid:Number(row.actor_uid)})])
  await client.query("INSERT INTO shared_odoo_backups(backup_id,job_id,manifest_sha256,source_registry_revision) VALUES($1,$2,$3,$4)",[job.requestId,row.id,stored.sha256,job.binding.registryRevision])
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',[randomUUID(),actorLabel({issuer:row.issuer,actorUid:Number(row.actor_uid)}),'shared_odoo_backup.verified',job.requestId,'Database snapshot and referenced files capture verified',{databaseSha256:manifest.database_sha256,filestoreSha256:manifest.contents_sha256}])
 })
}
export async function resolveOdooBackupAuthority(pool:Pool,runtime:SharedRuntimeConfig,job:SharedJob,options:{starting?:boolean}={}){
 const rows=await pool.query('SELECT id,control_tenant_id,issuer,actor_uid FROM shared_jobs WHERE business_key=$1 AND payload_digest=$2',[businessKey(job),payloadDigest(job)])
 if(rows.rowCount!==1)throw Error('shared_job_unavailable')
 const row=rows.rows[0]
 const base={controlTenantId:row.control_tenant_id as string,actor:{issuer:row.issuer as string,actorUid:Number(row.actor_uid)}}
 if(job.operation==='backup'){
  const record=await pool.query('SELECT manifest_sha256 FROM shared_odoo_backups WHERE backup_id=$1 AND job_id=$2',[job.requestId,row.id])
  return {...base,backupId:job.requestId,...(record.rowCount?{manifestSha256:record.rows[0].manifest_sha256 as string}:{})}
 }
 if(job.operation!=='restore')throw Error('unexpected_job')
 const approvals=await pool.query(`SELECT a.*,t.source_binding,t.runtime_scope,m.manifest_sha256,b.database_sha256,b.filestore_sha256
  FROM shared_restore_approvals a JOIN shared_odoo_restore_targets t ON t.approval_id=a.id
  JOIN shared_odoo_backups m ON m.backup_id=t.backup_id JOIN shared_backups b ON b.id=m.backup_id
  WHERE a.id=$1 AND a.backup_id=$2 AND a.control_tenant_id=$3 AND t.control_tenant_id=a.control_tenant_id AND t.backup_id=a.backup_id AND t.target_database=a.target_database`,[job.approvalId,job.backup.backupId,row.control_tenant_id])
 if(approvals.rowCount!==1)throw Error('shared_restore_approval_unavailable')
 const a=approvals.rows[0]
 assertSameBinding(job.binding,a.source_binding)
 if(a.runtime_scope!==runtime.projectName || a.database_sha256!==job.backup.databaseSha256 || a.filestore_sha256!==job.backup.filestoreSha256)throw Error('shared_artifact_mismatch')
 if(options.starting && (a.consumed_at || new Date(a.expires_at).getTime()<=Date.now()))throw Error('shared_restore_approval_unavailable')
 return {...base,backupId:job.backup.backupId,approvalId:job.approvalId,targetDatabase:a.target_database as string,manifestSha256:a.manifest_sha256 as string,databaseSha256:a.database_sha256 as string,filestoreSha256:a.filestore_sha256 as string}
}
/** Require the exact consumed approval and durable physical receipt before
 * using the isolated target in the commercial runner. */
export async function resolveCommercialOdooRestore(client:PoolClient,runtime:SharedRuntimeConfig,input:{tenantId:string;approvalId?:string;database:string}){
 if(!z.uuid().safeParse(input.approvalId).success)throw Error('shared_restore_approval_unavailable')
 const found=await client.query(`SELECT t.source_binding,t.backup_id,m.manifest_sha256,j.payload,j.payload_digest,j.business_key,j.receipt,j.issuer,j.actor_uid
  FROM shared_odoo_restore_targets t
  JOIN shared_restore_approvals a ON a.id=t.approval_id AND a.control_tenant_id=t.control_tenant_id
    AND a.target_database=t.target_database AND a.backup_id=t.backup_id
  JOIN shared_odoo_backups m ON m.backup_id=t.backup_id
  JOIN shared_jobs j ON j.control_tenant_id=t.control_tenant_id AND j.payload->>'approvalId'=a.id::text
  WHERE a.id=$1 AND t.control_tenant_id=$2 AND t.target_database=$3 AND t.runtime_scope=$4 AND a.consumed_at IS NOT NULL
    AND j.payload->>'operation'='restore' AND (j.state='verified' OR
      (j.state='queued' AND j.journal->>'stage'='waiting_commercial_reconcile'))
    AND j.receipt->>'status'='verified' AND j.receipt->>'payloadDigest'=j.payload_digest
    AND NOT EXISTS(SELECT 1 FROM shared_registry_bindings b WHERE b.database_name=t.target_database OR b.filestore=t.target_database)
  FOR SHARE OF t,a,j`,[input.approvalId,input.tenantId,input.database,runtime.projectName])
 if(found.rowCount!==1)throw Error('shared_restore_approval_unavailable')
 const row=found.rows[0],job=sharedJobSchema.parse(row.payload),receipt=sharedReceiptSchema.parse(row.receipt)
 if(job.operation!=='restore' || job.backup.backupId!==row.backup_id || input.database===job.binding.database ||
   receipt.operation!=='restore' || row.payload_digest!==payloadDigest(job) || receipt.businessKey!==businessKey(job) ||
   row.business_key!==receipt.businessKey)throw Error('shared_restore_approval_unavailable')
 const {enabled,...binding}=await resolveRegistryBinding(client,input.tenantId)
 if(!enabled)throw Error('tenant_binding_mismatch')
 assertSameBinding(binding,row.source_binding)
 assertSameBinding(binding,job.binding)
 assertSameBinding(binding,job.backup.binding)
 assertSameBinding(binding,receipt.binding)
 await requireJobAuthority(client,input.tenantId,{issuer:row.issuer,actorUid:Number(row.actor_uid)})
 return {binding,host:realRestoreHost(job.approvalId,runtime.domainSuffix),restore:{
  approvalId:job.approvalId,requestId:job.requestId,backupId:row.backup_id as string,
  digest:row.payload_digest as string,manifestSha256:row.manifest_sha256 as string,
 }}
}

export async function findVerifiedRestoreCommercialEffect(pool:Pool,controlTenantId:string,approvalId:string,database:string){
 const result=await pool.query(`SELECT payload,receipt FROM shared_jobs WHERE control_tenant_id=$1 AND state='verified'
  AND payload->>'operation'='reconfigure' AND payload->>'restore'='true' AND payload->>'restoreId'=$2
  AND payload->'binding'->>'database'=$3 AND payload->'binding'->>'filestore'=$3 ORDER BY created_at DESC LIMIT 1`,[controlTenantId,approvalId,database])
 if(!result.rowCount)return undefined
 const {payload,receipt}=result.rows[0],job=sharedReconfigureJobSchema.parse(payload)
 if(receipt?.database!==database || receipt.target_revision_id!==job.authority.target_revision_id ||
   receipt.order_id!==job.authority.order_id || receipt.observed_entitlement_digest!==job.authority.entitlement.digest)throw Error('shared_restore_unverified')
 return {revisionId:job.authority.target_revision_id,digest:job.authority.entitlement.digest}
}

export async function approveOdooRestore(pool:Pool,runtime:SharedRuntimeConfig,actor:RegistryActor,controlTenantId:string,input:unknown){
 const request=sharedRestoreApprovalRequestSchema.parse(input)
 z.uuid().parse(controlTenantId)
 return transaction(pool,async client=>{
  await client.query('SELECT pg_advisory_xact_lock($1)',[REGISTRY_ADVISORY_LOCK])
  await requireJobAuthority(client,controlTenantId,actor)
  const {enabled,...binding}=await resolveRegistryBinding(client,controlTenantId)
  if(!enabled)throw Error('tenant_unavailable')
  const rows=await client.query(`SELECT m.manifest_sha256,j.payload_digest FROM shared_odoo_backups m JOIN shared_backups b ON b.id=m.backup_id
   JOIN shared_jobs j ON j.id=m.job_id WHERE b.id=$1 AND b.control_tenant_id=$2 AND b.purged_at IS NULL AND j.state='verified' AND j.receipt->>'status'='verified'
   AND j.receipt->>'payloadDigest'=j.payload_digest`,[request.backup_id,controlTenantId])
  if(rows.rowCount!==1)throw Error('shared_backup_unavailable')
  const artifact=await readManifest(runtime,request.backup_id,binding.tenantId)
  if(rows.rows[0].manifest_sha256!==artifact.sha256)throw Error('shared_backup_unavailable')
  validateRealBackupManifest(artifact,{binding,payloadDigest:rows.rows[0].payload_digest})
  const approvalId=randomUUID(),target='liwan_scratch_'+randomUUID().replaceAll('-','')
  const reserved=await client.query('SELECT 1 FROM shared_registry_bindings WHERE database_name=$1 OR filestore=$1',[target])
  if(reserved.rowCount)throw Error('restore_target_reserved')
  const result=await client.query(`INSERT INTO shared_restore_approvals(id,backup_id,control_tenant_id,target_database,reason,expires_at,approved_by)
   VALUES($1,$2,$3,$4,$5,clock_timestamp()+interval '1 hour',$6) RETURNING expires_at`,[approvalId,request.backup_id,controlTenantId,target,request.reason,actorLabel(actor)])
  await client.query('INSERT INTO shared_odoo_restore_targets(approval_id,backup_id,control_tenant_id,target_database,source_binding,runtime_scope) VALUES($1,$2,$3,$4,$5,$6)',[approvalId,request.backup_id,controlTenantId,target,binding,runtime.projectName])
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)',[randomUUID(),actorLabel(actor),'shared_odoo_restore.approved',approvalId,request.reason])
  return {approval_id:approvalId,expires_at:new Date(result.rows[0].expires_at).toISOString()}
 })
}
export async function odooJobProgress(pool:Pool,tenantId:string,jobId:string){
 z.uuid().parse(tenantId);z.uuid().parse(jobId)
 const result=await pool.query(`SELECT j.id,j.state,j.payload->>'operation' AS operation,j.payload->>'approvalId' AS approval_id,m.backup_id
  FROM shared_jobs j LEFT JOIN shared_odoo_backups m ON m.job_id=j.id WHERE j.id=$1 AND j.control_tenant_id=$2`,[jobId,tenantId])
 if(result.rowCount!==1)throw Error('shared_job_unavailable')
 const r=result.rows[0]
 return {id:r.id,state:r.state,operation:r.operation,...(r.state==='verified' && r.backup_id?{backupId:r.backup_id}:{}),...(r.approval_id?{approvalId:r.approval_id}:{})}
}
export async function requireOdooRestorePublicationAuthority(client:import('pg').PoolClient,tenantId:string,actor:RegistryActor){
 if(!await actorHolds(client,actor,['vendor.tenants.manage','vendor.operations.run'],true))throw new RegistryError('restore_publication_forbidden',403)
 if(!(await client.query("SELECT id FROM tenants WHERE id=$1 AND commercial_mode='saas' AND operations_enabled=true FOR SHARE",[tenantId])).rowCount)throw new RegistryError('tenant_operations_unavailable')
}
/** The restore registry file the guard reads (`LIWAN_RESTORE_REGISTRY_PATH`): restore targets only, never the tenant registry. */
async function restoreRegistryPath(stateDir:string){
 const dir=join(stateDir,'restore-registry')
 // On a prepared host init-host.sh made the directory and it belongs to the effect account: it is never chmod-ed here (the worker is not the owner).
 // Only a directory this call just created (local, dev, test) gets its mode, because mkdir's own mode is masked by the umask.
 const created=await mkdir(dir,{recursive:true});assertNoSymlink(dir);if(created)await chmod(dir,REGISTRY_DIR_MODE)
 return join(dir,'registry.json')
}
async function syncRestoreRegistryDirectory(path:string){
 const directory=await open(dirname(path),'r')
 try{await directory.sync()}finally{await directory.close()}
}
/** Write a file whole and durable, then rename it over `target`: a reader meets the old file or the new one, never a partial one. */
async function replaceDurable(target:string,bytes:string,mode:number){
 const temp=target+'.'+randomUUID()
 const file=await open(temp,'wx',mode)
 try{
  try{await file.chmod(mode);await file.writeFile(bytes);await file.sync()}finally{await file.close()}
  await rename(temp,target)
 }catch(error){await unlink(temp).catch(()=>undefined);throw error}
}
function parseRestoreRegistry(bytes:string){
 return z.strictObject({schemaVersion:z.literal(1),snapshotRevision:z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER-1),targets:z.array(registryTargetSchema)}).parse(JSON.parse(bytes))
}
function restoreTenantId(approvalId:string){return 'r'+approvalId.replaceAll('-','')}
async function planRestoreRoute(path:string,approvalId:string,host:string,database:string){
 const previous=await (async()=>{assertNoSymlink(path);return readFile(path,'utf8')})()
  .catch((error:NodeJS.ErrnoException)=>{if(error.code==='ENOENT')return null;throw error})
 const existing=previous===null ? {schemaVersion:1,snapshotRevision:0,targets:[] as Array<z.infer<typeof registryTargetSchema>>} : parseRestoreRegistry(previous)
 // Parsed through the schema so the key order matches what is read back: a republished route compares equal, not as a conflict.
 const target=registryTargetSchema.parse({tenantId:restoreTenantId(approvalId),host,database,filestore:database,enabled:true,registryRevision:1})
 const old=existing.targets.find(t=>t.host===host)
 if(old){if(JSON.stringify(old)!==JSON.stringify(target))throw Error('shared_restore_route_conflict');return {previous,next:null}}
 existing.targets.push(target);existing.snapshotRevision++
 return {previous,next:JSON.stringify(existing)}
}

/** The barrier of one publication attempt: the approval, the audit row that alone proves its COMMIT, and the registry bytes it displaced. */
const restoreBarrierSchema=z.strictObject({approvalId:z.uuid(),auditId:z.uuid(),previous:z.string().nullable()})
const RESTORE_BARRIER_MODE=0o600
function restoreRepairRequired(cause?:unknown):RegistryError{
 console.error('[control-plane] restore_publication_unverified: when restore-registry/registry.json.pending exists, restore hosts stay closed. Stop every restore publisher, then run reconcileRestorePublication, which keeps a committed route or restores the previous registry and removes the barrier.')
 return Object.assign(new RegistryError('restore_publication_unverified'),{cause})
}
async function requireNoRestoreBarrier(path:string){
 try{await lstat(`${path}.pending`)}catch(error){if((error as NodeJS.ErrnoException).code==='ENOENT')return}
 throw restoreRepairRequired()
}

/** Persist recovery evidence and the barrier before any route rename. The tenant registry's recovery tool must not clear this marker. */
async function beginRestoreBarrier(path:string,approvalId:string,auditId:string,previous:string|null){
 try{
  // Renamed into place whole: a crash leaves no barrier or a complete one, never a marker without the previous bytes.
  await replaceDurable(`${path}.pending`,JSON.stringify({approvalId,auditId,previous}),RESTORE_BARRIER_MODE)
  await syncRestoreRegistryDirectory(path)
 }catch{throw restoreRepairRequired()}
}
/** Only a COMMIT that the audit row proved gets here: the route rename is made durable before any reader passes. */
async function clearRestoreBarrier(path:string){
 try{
  await syncRestoreRegistryDirectory(path)
  await unlink(`${path}.pending`)
 }catch{throw restoreRepairRequired()}
}
async function readRestoreBarrier(path:string){
 try{
  assertNoSymlink(`${path}.pending`)
  const barrier=restoreBarrierSchema.parse(JSON.parse(await readFile(`${path}.pending`,'utf8')))
  // The previous bytes are the only copy of the routes the failed attempt displaced: a copy that cannot be served is not restored.
  if(barrier.previous!==null)parseRestoreRegistry(barrier.previous)
  return barrier
 }catch(error){
  if((error as NodeJS.ErrnoException).code==='ENOENT')throw new RegistryError('restore_barrier_absent')
  throw new RegistryError('restore_barrier_invalid')
 }
}
/** The previous registry again, or no registry file when the failed attempt created it. The worker's compensation and the operator's repair share it. */
async function restorePreviousRoute(path:string,previous:string|null){
 if(previous!==null){await replaceDurable(path,previous,REGISTRY_FILE_MODE);return}
 await unlink(path).catch((error:NodeJS.ErrnoException)=>{if(error.code!=='ENOENT')throw error})
}
/** Whether one publication attempt COMMITted. Its audit id exists nowhere else, so that row is the proof; the registry advisory
 * lock lets a COMMIT still in flight finish before the row is read. */
async function restoreRouteCommitted(pool:Pool,auditId:string){
 return transaction(pool,async verifier=>{
  await verifier.query('SELECT pg_advisory_xact_lock($1)',[REGISTRY_ADVISORY_LOCK])
  return (await verifier.query("SELECT 1 FROM audit_events WHERE id=$1 AND action='shared_odoo_restore.route_published'",[auditId])).rowCount===1
 })
}

function restoreCommitOutcomeUnknown(error:unknown):boolean{
 const failure=error as {code?:unknown;severity?:unknown}|null
 return typeof failure?.code!=='string' || failure.severity==='FATAL' || failure.severity==='PANIC' || failure.code==='40003'
  || (failure.code!=='57014' && isTransientDatabaseError(error))
}
/** Separate restore registry only. Caller must freshly observe the exact effect first. */
export async function publishOdooRestore(pool:Pool,runtime:SharedRuntimeConfig,actor:RegistryActor,approvalId:string,observe:(job:SharedJob)=>Promise<unknown>,options:{runner?:CommercialRestoreRunner}={}){
 z.uuid().parse(approvalId)
 const rows=await pool.query(`SELECT j.payload,j.receipt,j.payload_digest,j.control_tenant_id,t.target_database FROM shared_jobs j
  JOIN shared_odoo_restore_targets t ON t.approval_id::text=j.payload->>'approvalId'
  JOIN shared_restore_approvals a ON a.id=t.approval_id
  WHERE t.approval_id=$1 AND t.runtime_scope=$2 AND j.state='verified' AND a.consumed_at IS NOT NULL`,[approvalId,runtime.projectName])
 if(rows.rowCount!==1)throw Error('shared_restore_unverified')
 const row=rows.rows[0],job=row.payload as SharedJob
 const receipt=sharedReceiptSchema.parse(row.receipt)
 if(receipt.payloadDigest!==payloadDigest(job) || receipt.businessKey!==businessKey(job) || receipt.operation!=='restore')throw Error('shared_restore_unverified')
 assertSameBinding(receipt.binding,job.binding)
 await transaction(pool,client=>requireOdooRestorePublicationAuthority(client,row.control_tenant_id,actor))
 const result=await observe(job) as {state?:string;verified?:boolean;payloadDigest?:string;businessKey?:string;binding?:unknown}
 if(result.state!=='present'||!result.verified||result.payloadDigest!==receipt.payloadDigest||result.businessKey!==receipt.businessKey)throw Error('shared_restore_unverified')
 assertSameBinding(result.binding,job.binding)
 const host=realRestoreHost(approvalId,runtime.domainSuffix)
 // Observe/reconcile the approved target, never the source registry database.
 // Enqueue commits independently so a 409 does not discard the repair work.
 const preflight=await pool.connect()
 let commercial:Awaited<ReturnType<typeof prepareCommercialRestorePublication>>
 try{
  await requireOdooRestorePublicationAuthority(preflight,row.control_tenant_id,actor)
  commercial=await prepareCommercialRestorePublication(pool,preflight,row.control_tenant_id,{database:row.target_database,filestore:row.target_database,host},options.runner,approvalId)
 }finally{preflight.release()}
 if(commercial.reason==='commercial_reconcile_failed')throw new RegistryError('restore_publication_unverified')
 if(!commercial.ready)throw new RegistryError('commercial_reconciliation_pending')
 // Hold authority through the rename and audit. Keep the file lock through compensation even if PostgreSQL ends the session.
 const path=await restoreRegistryPath(runtime.stateDir)
 const client=await pool.connect()
 let released=false
 const release=(destroy?:boolean)=>{if(!released){released=true;client.release(destroy)}}
 const lockRegistry=(db:PoolClient)=>db.query('SELECT pg_advisory_xact_lock($1)',[REGISTRY_ADVISORY_LOCK])
 try{
  await client.query('BEGIN')
  await lockRegistry(client)
  await requireOdooRestorePublicationAuthority(client,row.control_tenant_id,actor)
  const {enabled,...sourceBinding}=await resolveRegistryBinding(client,row.control_tenant_id)
  if(!enabled)throw Error('tenant_unavailable')
  assertSameBinding(sourceBinding,job.binding)
  const current=await client.query("SELECT 1 FROM shared_jobs WHERE payload_digest=$1 AND state='verified' AND receipt=$2::jsonb FOR SHARE",[row.payload_digest,JSON.stringify(receipt)])
  if(current.rowCount!==1)throw Error('shared_restore_unverified')
  if(!await revalidateCommercialRestorePublication(client,row.control_tenant_id,commercial.snapshot))throw new RegistryError('commercial_reconciliation_pending')
  await withPublicationLockInExistingDirectory(path,async()=>{
   await requireNoRestoreBarrier(path)
   const auditId=randomUUID()
   const {previous,next}=await planRestoreRoute(path,approvalId,host,row.target_database)
   await beginRestoreBarrier(path,approvalId,auditId,previous)
   // From here the barrier yields to one thing only: the audit row that proves this attempt's COMMIT. Every other ending keeps
   // it (readers stay closed) for reconcileRestorePublication and rejects with restore_publication_unverified.
   let renamed=false,committing=false,committed=false
   try{
    // The route is durable before its audit row can be committed: a committed row always has its route on disk.
    if(next!==null){await replaceDurable(path,next,REGISTRY_FILE_MODE);renamed=true;await syncRestoreRegistryDirectory(path)}
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)',[auditId,actorLabel(actor),'shared_odoo_restore.route_published',approvalId,'Verified isolated restore route'])
    committing=true
    await client.query('COMMIT')
    committed=true
   }catch(error){
    if(committing && restoreCommitOutcomeUnknown(error)){
     release(true)
     // Until the audit row can be read the outcome is unknown, so the route file is left exactly as it is.
     try{committed=await restoreRouteCommitted(pool,auditId)}
     catch(cause){throw restoreRepairRequired(cause)}
     if(committed)console.info('[control-plane] restore publication COMMIT verified after an unknown outcome; route kept')
    }else{
     try{await client.query('ROLLBACK');release()}catch{release(true)}
    }
    if(!committed){
     // Known not to have committed: the previous snapshot goes back now, and the barrier still stays for the operator.
     if(renamed)await restorePreviousRoute(path,previous).catch(()=>console.error('[control-plane] restore publication could not restore the previous registry; reconcileRestorePublication must'))
     throw restoreRepairRequired(error)
    }
   }
   await clearRestoreBarrier(path)
  })
 }catch(error){
  if(!released)try{await client.query('ROLLBACK')}catch{release(true)}
  throw error
 }finally{release()}
 return {approvalId,host,database:row.target_database}
}
/** The approval whose failed publication holds the restore registry closed, or null when no barrier exists.
 * A barrier that cannot be read throws `restore_barrier_invalid`: it is repaired by the operator, never cleared by a caller. */
export async function restoreBarrierApproval(stateDir:string){
 const path=await restoreRegistryPath(stateDir)
 return readRestoreBarrier(path).then(barrier=>barrier.approvalId,(error:unknown)=>{if((error as {code?:unknown}).code==='restore_barrier_absent')return null;throw error})
}
/** Repair for the barrier a failed `publishOdooRestore` left at `<stateDir>/restore-registry/registry.json.pending`.
 * Who runs it: the shared worker's dispatcher, for a publication that failed behind its own barrier, and the operator of
 * the control-plane host, with the runtime role's database URL and write access to that directory after stopping every
 * restore publisher. It takes the publication lock, so it refuses while a publisher runs or a crashed one left
 * `.publisher-lock`; release that lock by hand only once that publisher is confirmed gone. No HTTP route exposes it.
 * What it does: it asks the audit table whether the barrier's attempt COMMITted, and makes the registry file and the
 * publication row follow that answer, so a failure is not terminal. A committed route file is left as written and its row
 * set `published`; otherwise the previous registry bytes are restored, or the registry file removed when the attempt
 * created it, and the row is queued again for the worker. The row is changed first and the barrier removed last, so a
 * repair that is interrupted leaves readers closed and can be run again. The audit table is only read. */
export async function reconcileRestorePublication(pool:Pool,runtime:SharedRuntimeConfig){
 const path=await restoreRegistryPath(runtime.stateDir)
 return withPublicationLockInExistingDirectory(path,async()=>{
  const barrier=await readRestoreBarrier(path)
  const committed=await restoreRouteCommitted(pool,barrier.auditId)
  await pool.query(committed
   ?"UPDATE shared_restore_publications SET status='published',code=NULL,host=$3,updated_at=now() WHERE approval_id=$1 AND runtime_scope=$2"
   :"UPDATE shared_restore_publications SET status='queued',code=NULL,host=NULL,updated_at=now() WHERE approval_id=$1 AND runtime_scope=$2",
   committed?[barrier.approvalId,runtime.projectName,realRestoreHost(barrier.approvalId,runtime.domainSuffix)]:[barrier.approvalId,runtime.projectName])
  if(!committed)await restorePreviousRoute(path,barrier.previous)
  await clearRestoreBarrier(path)
  return {approvalId:barrier.approvalId,auditId:barrier.auditId,committed}
 })
}
