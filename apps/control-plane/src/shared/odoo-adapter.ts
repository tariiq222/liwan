import { billingSourceFeedsSql, provisioningActor } from './commercial-enrollment-authority.js'
import { randomUUID } from 'node:crypto'
import { assertReconfigureAuthority, type SubscriptionRunner } from './subscription-reconfigure.js'
import type { ObserveRunner } from './subscription-reconcile.js'
import { z } from 'zod'
import type { Pool } from 'pg'
import type { SharedJob,SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { sharedObservationSchema } from '@liwan/commercial-contracts/shared'
import type { Config } from '../config.js'
import { isTransientDatabaseError,transaction } from '../db.js'
import { bindJob,businessKey,payloadDigest } from './provisioning.js'
import { foundingDigest,type FoundingPayload } from './founding-payload.js'
import { loadSharedRuntimeConfig } from './runtime-config.js'
import { CAPTURE_LEASE_MS, type SharedFencedAdapter } from './job-worker.js'
import { createSourceClient } from '../billing-source/client.js'
import { PROVISION_ERROR_CODES } from './job-quarantine.js'
import { provisionAdmin, requireOnboardingAuthority } from './onboarding.js'
import { requireJobAuthority } from './job-store.js'
import { publishRegistryMutation, readCompletedRegistry, recoverRegistry, withFoundingPublicationLock } from './registry-store.js'
import { lstat } from 'node:fs/promises'
import { createAdminPasswordRunner } from './admin-password-runner.js'
import { createTenantStatusRunner } from './tenant-status-runner.js'
import { forgetPushedStatus } from '../entitlements/lifecycle.js'
import { openEffectChannel, type EffectName } from './effect-channel.js'
import { resolveOdooBackupAuthority,recordOdooBackup,resolveCommercialOdooRestore,findVerifiedRestoreCommercialEffect } from './odoo-backup.js'
import { assertFoundingExecutionCurrent, executionNamesJob, requireCleanedFoundingObservation, completeFoundingExecution, confirmFoundingExecution, markFoundingExecutionClosing, publishFoundingExecution, readFoundingExecution, requireFoundingExecutionConfirmation, requireFoundingExecutionPublication, type FoundingExecutionPermit, type FoundingExecutionProof } from '../billing-source/founding-execution.js'
import { foundingExecutionBindingSchema, foundingExecutionGrantSchema, sameExecutionBinding, sameExecutionGrant, validateFoundingExecutionReply } from '../billing-source/founding-execution-wire.js'

/** The request the subscription effect receives; `admin_login` is sent only when the control plane stored one. */
export function subscriptionRequest(input:{job:SharedReconfigureJob;action:'observe'|'reconfigure';attemptId:string;fence:number},adminLogin?:string|null){
  return {action:input.action,tenant:{database:input.job.binding.database,host:input.job.host},...input.job.authority,attemptId:input.attemptId,fence:input.fence,
    ...(typeof adminLogin==='string' && adminLogin.length>0?{admin_login:adminLogin}:{})}
}
/** Source usage/subscription observations must match the current source binding.
 * Isolated restores use separately verified authority and never use the source service. */
export function subscriptionObservationRequest(binding:{tenantId:string;database:string;filestore:string;registryRevision:number;host:string},input:{database:string;quiet?:true}){
  if(binding.database!==input.database || binding.filestore!==input.database)throw Error('tenant_binding_mismatch')
  return {action:'observe',tenant:{database:binding.database,host:binding.host},attemptId:randomUUID(),fence:0,...(input.quiet?{quiet:true}:{})}
}

/** The founding part of a provision request, the same for `observe` and `apply`: the stored payload, which the job names by its digest. A job
 * and a row that do not agree are refused here, before the gate is called. */
function foundingPart(job:Extract<SharedJob,{operation:'provision'}>,stored:FoundingPayload|null):{founding?:FoundingPayload}{
  if(job.foundingSha256!==(stored?foundingDigest(stored):undefined))throw Error('shared_job_identity_corrupt')
  return stored?{founding:stored}:{}
}

/** Whether a failed apply may have left plaintext behind, so that a reconcile sweeps it.
 * A killed backup or restore leaves its private plaintext directory under `backups/<id>/`. A refusal that ran no
 * effect left nothing, and provision writes no backup plaintext at all. A reconcile refused because another attempt
 * owns the gate or has a live container is reported as `shared_effect_unverified`, which does arrive here: the
 * effect's own reconcile check refuses it before removing anything, so it is reconciled and sweeps nothing. */
export function reconcileAfterFailure(operation:SharedJob['operation'],error:unknown):boolean{
  if(operation==='provision')return false
  const code=error instanceof Error?error.message:''
  return code!=='runtime_writer_present'
}

/** The longest an effect may say nothing. Every stage has its own limits and a long one reports that it still moves, so the
 * whole job has no total here: a large workspace takes the time it takes. */
const EFFECT_SILENCE_MS=30*60*1000
/** The longest an on-demand backup may say nothing: it uploads a whole workspace and reports that it still moves. */
const CAPTURE_SILENCE_MS=30*60*1000
/** The longest an on-demand backup may take in all. The host ends its own capture at the time its size allows, `ceiling_seconds` of
 * `deploy/backup/watch.py`: an hour and one more second for each 2 MiB. The worker does not know the size, so this backstop is that ceiling
 * for the workspace the file works out, 10 GiB of files and a 2 GiB database: 2 hours and 42 minutes. */
const CAPTURE_LIMIT_MS=(3600+12*1024/2)*1000
/** How often a running backup proves its lease, its person's grant and its tenant again. */
export const CAPTURE_HEARTBEAT_MS=15_000
/** The gate's answer to a finished backup (`tenant_backup_effect`). */
const captureResultSchema=z.strictObject({state:z.literal('captured'),capturedAt:z.iso.datetime({offset:true})})
const SUBSCRIPTION_EFFECT={effect:'subscription_effect',permits:['modules','apply']} as const
const PROVISION_CLEANUP_EFFECT={effect:'provision_cleanup_effect',permits:['clean-up']} as const
/** The gate's answer to a clean-up that ran: every step is done or had nothing to do. */
const cleanUpStep=(...done:string[])=>z.looseObject({state:z.enum(['absent',...done])})
const cleanUpResultSchema=z.strictObject({dryRun:z.literal(false),database:cleanUpStep('dropped'),filestore:cleanUpStep('removed','resumed'),credential:cleanUpStep('removed'),
  classification:cleanUpStep('removed'),pending:cleanUpStep('removed'),reservation:cleanUpStep('removed'),gate:cleanUpStep('released')})
/** Non-reclaimable physical reservation + current durable claim per stage.
 * Losing the control connection cancels the owned child and cannot activate.
 * Unknown physical state always remains quarantined. */
export function createOdooAdapter(pool:Pool,config:Config,signal:AbortSignal):SharedFencedAdapter & Required<import('../commercial/invitation-odoo.js').OdooPasswordAdapter> & {setTenantStatus:import('../commercial/suspension.js').TenantStatusRunner;reconcileBackup(job:SharedJob,attemptId?:string):Promise<'done'>} {
  if(!config.sharedRuntimeConfigPath || !config.tenantRegistryPath)throw Error('shared_adapter_unavailable')
  const runtime=loadSharedRuntimeConfig(config.sharedRuntimeConfigPath)
  const retrySource=config.billingSource?.key?createSourceClient({sourceUrl:config.billingSource.sourceUrl,key:config.billingSource.key,signal}):undefined
  const foundingExecution:SharedFencedAdapter['foundingExecution']=retrySource?async request=>{
    if(!config.founding && ['issue','consume','publish','deliver'].includes(request.action)){
      const closing=request.action==='issue'?await readFoundingExecution(pool,request.binding.job_id):undefined
      if(!closing || closing.state!=='closing' || closing.grant!==null || !sameExecutionBinding(closing.binding,request.binding))throw Error('founding_execution_paused')
    }
    return retrySource.foundingExecution(request)
  }:undefined
  const adminPasswordRunner=createAdminPasswordRunner(pool,config)
  const tenantStatusRunner=createTenantStatusRunner(pool,config,signal)
  const execute=async(job:SharedJob,action:'observe'|'apply'|'reconcile',claim?:{jobId?:string;attemptId:string;fence:number;foundingExecution?:FoundingExecutionProof;assertOwned:()=>Promise<void>},attemptId?:string)=>{
    const authority=job.operation==='provision'?null:await resolveOdooBackupAuthority(pool,runtime,job,{starting:action==='apply'})
    const commercial = job.operation==='restore' && action==='observe' && authority && 'targetDatabase' in authority && typeof authority.targetDatabase==='string'
      ? await findVerifiedRestoreCommercialEffect(pool,authority.controlTenantId,job.approvalId,authority.targetDatabase)
      : undefined
    const onboarding=job.operation==='provision'?await pool.query(`SELECT o.admin_name,o.admin_login,o.host,o.issuer,o.actor_uid,o.request_id,o.control_tenant_id,o.founding,o.stage,t.name,j.id AS job_id,
      ${billingSourceFeedsSql('o.control_tenant_id')} AS source_owned FROM shared_onboardings o
      JOIN tenants t ON t.id=o.control_tenant_id JOIN shared_jobs j ON j.id=o.job_id
      WHERE o.request_id=$1 AND o.job_digest=$2 AND j.payload_digest=o.job_digest AND o.tenant_slug=$3 AND o.database_name=$4`,[job.requestId,payloadDigest(job),job.binding.tenantId,job.binding.database]):null
    if(job.operation==='provision' && !onboarding?.rowCount)throw Error('shared_onboarding_missing')
    const row=onboarding?.rows[0]
    const observationProof=action==='observe' && job.operation==='provision' && job.foundingSha256 && row.founding===null && row.stage==='active'
      ?await transaction(pool,client=>requireCleanedFoundingObservation(client,row.job_id,job)):undefined
    const founding=job.operation==='provision' && !observationProof?foundingPart(job,row.founding):{}
    const proof=claim?.foundingExecution
    if(action==='apply' && job.operation==='provision'){
      if((row.source_owned || job.foundingSha256) && !proof){
        const existing=row.job_id?await readFoundingExecution(pool,row.job_id):undefined
        if(existing)await markFoundingExecutionClosing(pool,{binding:existing.binding})
        throw Error('founding_execution_unconfirmed')
      }
      if(proof && (!retrySource || !config.founding || !job.foundingSha256 || claim?.jobId!==row.job_id
        || proof.binding.job_id!==row.job_id || proof.binding.request_id!==job.requestId || proof.binding.control_tenant_id!==row.control_tenant_id
        || proof.binding.attempt_id!==claim.attemptId || proof.binding.fence!==claim.fence || proof.binding.payload_digest!==payloadDigest(job)
        || proof.binding.founding_digest!==job.foundingSha256 || proof.binding.database!==job.binding.database || proof.binding.filestore!==job.binding.filestore || proof.binding.host!==row.host))throw Error('founding_execution_identity')
    }else if(proof)throw Error('founding_execution_identity')
    const assertCurrent = async () => {
      if(!claim)throw Error('shared_claim_missing')
      await claim.assertOwned()
      if(job.operation==='provision'){
        await transaction(pool,client=>requireOnboardingAuthority(client,provisioningActor(config,row)))
        if(proof){
          const request={action:'status' as const,binding:proof.binding,grant:proof.grant}
          const status=validateFoundingExecutionReply(request,await retrySource!.foundingExecution(request))
          if(!status.ok || status.state!=='consumed')throw Error('founding_execution_refused')
          await transaction(pool,client=>assertFoundingExecutionCurrent(client,proof,'apply'))
        }
      }
      else {
        const current=await resolveOdooBackupAuthority(pool,runtime,job)
        if(JSON.stringify(current)!==JSON.stringify(authority))throw Error('shared_effect_authority_changed')
        await transaction(pool,client=>requireJobAuthority(client,current.controlTenantId,current.actor))
      }
    }
    if(action==='apply' && proof)await assertCurrent()
    if(signal.aborted)throw Error('shared_worker_stopping')
    return new Promise<unknown>((resolve,reject)=>{
      let result:unknown,failed=false,checking=false,chain=Promise.resolve(),errorCode:string|undefined
      const fail=()=>{if(!failed){failed=true;channel.stop()}}
      const channel=openEffectChannel({config,effect:job.operation==='provision'?'odoo_effect':'odoo_backup',
        request:{action,job,businessKey:businessKey(job),payloadDigest:payloadDigest(job),...(job.operation==='provision'?{admin:provisionAdmin(row),companyName:row.name,host:row.host,controlTenantId:row.control_tenant_id,...founding}:{authority,...(commercial?{commercial}:{})}),...(claim?{attemptId:claim.attemptId,fence:claim.fence}:attemptId?{attemptId,fence:0}:{}),...(proof?{foundingExecution:{binding:proof.binding,grant:proof.grant}}:observationProof?{foundingExecution:observationProof,attemptId:observationProof.binding.attempt_id,fence:observationProof.binding.fence}:{})},
        onFault:fail,
        onLine:line=>{
          clearTimeout(silence);silence=setTimeout(stalled,EFFECT_SILENCE_MS)
          chain=chain.then(async()=>{
            if(failed)return
            const message=JSON.parse(line)
            if(message.progress===true)return
            if(message.permit){
              // A reconcile never mutates tenant data: it removes the plaintext a killed attempt left behind, and takes no permit.
              const stages=action==='reconcile'?[]:job.operation==='provision'?['runtime','reserve','install','policy','password','admin','complete','release']:job.operation==='backup'?['runtime','reserve','capture','complete','release']:['runtime','reserve','restore-database','restore-filestore','verify','complete','release']
              if(!claim || !stages.includes(message.permit))throw Error('shared_protocol_invalid')
              await assertCurrent()
              if(job.operation==='restore' && ['runtime','reserve','restore-database'].includes(message.permit))await resolveOdooBackupAuthority(pool,runtime,job,{starting:true})
              if(job.operation==='provision' && ['policy','password','admin','complete'].includes(message.permit)) await pool.query("UPDATE shared_onboardings SET stage='verifying' WHERE request_id=$1 AND stage IN ('queued','verifying')",[job.requestId])
              if(proof)await transaction(pool,client=>assertFoundingExecutionCurrent(client,proof,'apply'))
              if(failed || signal.aborted)throw Error('shared_lease_lost')
              channel.send({proceed:true,...(proof?{foundingExecution:{binding:proof.binding,grant:proof.grant}}:{})})
            }else if(Object.hasOwn(message,'result')){if(result!==undefined)throw Error('shared_protocol_invalid');result=message.result}
            else if(Object.keys(message).length===1 && typeof message.error_code==='string'){
              // Only allowlisted non-secret refusal codes surface; anything else stays opaque.
              errorCode=PROVISION_ERROR_CODES.has(message.error_code)?message.error_code:'shared_effect_unverified'
              fail()
            }
            else throw Error('shared_effect_unverified')
          }).catch(fail)
        },
        onClose:code=>{
          clearTimeout(silence);clearInterval(heartbeat);signal.removeEventListener('abort',abort)
          void chain.then(()=>{
            if(errorCode)reject(Error(errorCode))
            else if(failed || code!==0 || result===undefined)reject(Error('shared_effect_unverified'))
            else resolve(result)
          })
        }})
      const stalled=()=>{errorCode??='shared_effect_timeout';fail()}
      let silence=setTimeout(stalled,EFFECT_SILENCE_MS)
      const abort=()=>{errorCode??='shared_worker_stopping';fail()}
      signal.addEventListener('abort',abort,{once:true})
      const heartbeat=setInterval(()=>{
        if(!claim || checking || failed)return
        checking=true
        assertCurrent().catch(fail).finally(()=>{checking=false})
      },15000)
    })
  }
  /** One effect whose permits are answered with a plain `proceed`, for its own stages only and each time `assertOwned` has passed again. It is called with the stage of a permit, and without one by the heartbeat. */
  const permitExecute=async({effect,permits}:{effect:EffectName;permits:readonly string[]},request:Record<string,unknown>,assertOwned?:(permit?:string)=>Promise<void>,cancel?:AbortSignal)=>{
    if(signal.aborted)throw Error('shared_worker_stopping')
    if(cancel?.aborted)throw Error('observe_aborted')
    return new Promise<unknown>((resolve,reject)=>{
      let result:unknown,error:Error|undefined,chain=Promise.resolve()
      const fail=(e:unknown)=>{error??=e instanceof Error?e:Error('shared_effect_unverified');channel.stop()}
      const channel=openEffectChannel({config,effect,request,
        onFault:()=>fail(Error('shared_protocol_invalid')),
        onLine:line=>{
          chain=chain.then(async()=>{
            if(error)return
            const message=JSON.parse(line)
            if(message.permit){
              if(!assertOwned || !permits.includes(message.permit))throw Error('shared_protocol_invalid')
              await assertOwned(message.permit)
              if(error || signal.aborted)throw Error('shared_lease_lost')
              channel.send({proceed:true})
            }else if(message.error_code)throw Error(message.error_code)
            else if(Object.hasOwn(message,'result') && result===undefined)result=message.result
            else throw Error('shared_protocol_invalid')
          }).catch(fail)
        },
        onClose:code=>{
          clearTimeout(timer);clearInterval(heartbeat);signal.removeEventListener('abort',abort);cancel?.removeEventListener('abort',cancelled)
          void chain.then(()=>error?reject(error):code!==0 || result===undefined?reject(Error('shared_effect_unverified')):resolve(result))
        }})
      const abort=()=>fail(Error('shared_worker_stopping'))
      const cancelled=()=>fail(Error('observe_aborted'))
      signal.addEventListener('abort',abort,{once:true});cancel?.addEventListener('abort',cancelled,{once:true})
      const timer=setTimeout(()=>fail(Error('shared_effect_timeout')),30*60*1000)
      const heartbeat=setInterval(()=>{if(assertOwned)void assertOwned().catch(fail)},15000)
    })
  }
  const subscriptionRunner:SubscriptionRunner=async input=>{
    const {job}=input
    const assertCurrent=async()=>{
      await input.assertOwned()
      return transaction(pool,async client=>{
        await assertReconfigureAuthority(client,job)
        if(!job.restore)return undefined
        const target=await resolveCommercialOdooRestore(client,runtime,{tenantId:job.controlTenantId,approvalId:job.restoreId,database:job.binding.database})
        if(job.binding.filestore!==job.binding.database || job.binding.tenantId!==target.binding.tenantId ||
          job.binding.registryRevision!==target.binding.registryRevision)throw Error('tenant_binding_mismatch')
        return target
      })
    }
    const target=await assertCurrent()
    // The enrolment administrator is the one stored in the control plane's onboarding record.
    // Older tenants without it get no login, and the effect then grants no roles.
    const admin=input.action==='reconfigure'?await pool.query("SELECT admin_login FROM shared_onboardings WHERE control_tenant_id=$1 AND database_name=$2 AND ($3::text IS NULL OR host=$3) AND stage='active'",[job.controlTenantId,target?.binding.database??job.binding.database,target?null:job.host]):undefined
    const request=subscriptionRequest(input,admin?.rowCount===1?admin.rows[0].admin_login:undefined)
    return permitExecute(SUBSCRIPTION_EFFECT,target?{...request,tenant:{...request.tenant,host:target.host},restore:target.restore}:request,async permit=>{await assertCurrent();if(permit)input.onMutationPermit()})
  }
  const observeSubscription:ObserveRunner=async input=>{
    const row=await pool.query('SELECT host,tenant_id AS "tenantId",database_name AS database,filestore,registry_revision::float8 AS "registryRevision" FROM shared_registry_bindings WHERE control_tenant_id=$1 AND enabled=true',[input.tenant_id])
    if(!row.rowCount)throw Error('tenant_binding_mismatch')
    return await permitExecute(SUBSCRIPTION_EFFECT,subscriptionObservationRequest(row.rows[0],input),undefined,input.signal) as Awaited<ReturnType<ObserveRunner>>
  }
  const observeRestoreSubscription:ObserveRunner=async input=>{
    if(!z.uuid().safeParse(input.restore_id).success)throw Error('shared_restore_approval_unavailable')
    const target=await transaction(pool,client=>resolveCommercialOdooRestore(client,runtime,{tenantId:input.tenant_id,approvalId:input.restore_id,database:input.database}))
    const result=await permitExecute(SUBSCRIPTION_EFFECT,{
      action:'observe',tenant:{database:input.database,host:target.host},restore:target.restore,attemptId:randomUUID(),fence:0,
    },undefined,input.signal) as Awaited<ReturnType<ObserveRunner>> & {database?:string}
    if(result.database!==input.database)throw Error('tenant_binding_mismatch')
    return result
  }
  // The same read-only observe action; the collector validates every field it keeps.
  const observeUsage:NonNullable<SharedFencedAdapter['observeUsage']>=async input=>await observeSubscription(input) as unknown
  /** Sweep the plaintext a killed attempt left under `backups/`: the effect removes it only when no other attempt's
   * container or gate is still live. */
  const reconcileBackup=async(job:SharedJob,attemptId?:string)=>{
    if(job.operation==='provision')throw Error('unexpected_job')
    const result=z.object({state:z.literal('done')}).parse(await execute(job,'reconcile',undefined,attemptId))
    return result.state
  }
  /** One workspace's scheduled capture, run now by the gate's backup instance. The stream is closed, which stops the capture, when the
   * job is no longer this worker's to run, when `stopping` fires and when it takes longer than any capture may. A stopped capture settles only
   * once the host has ended it, so the next one finds its instance free. */
  const capture:NonNullable<SharedFencedAdapter['capture']>=async({job,assertOwned,stopping})=>{
    if(!config.backupSocket)throw Error('backup_unavailable')
    let ownedAt=Date.now()
    await assertOwned()
    stopping.throwIfAborted()
    return new Promise<{capturedAt:string}>((resolve,reject)=>{
      let capturedAt:string|undefined,failure:Error|undefined,checking=false
      const fail=(error:Error)=>{if(!failure){failure=error;channel.stop()}}
      const channel=openEffectChannel({config,effect:'tenant_backup_effect',scope:'backup',
        request:{schemaVersion:1,tenantId:job.binding.tenantId,requestId:job.requestId},
        onFault:()=>fail(Error('shared_effect_unverified')),
        onLine:line=>{
          silence.refresh()
          try{
            const message=JSON.parse(line)
            if(message.progress===true)return
            if(typeof message.error_code==='string')return fail(Error(message.error_code))
            if(capturedAt!==undefined)throw Error('shared_protocol_invalid')
            capturedAt=new Date(captureResultSchema.parse(message.result).capturedAt).toISOString()
          }catch{fail(Error('shared_protocol_invalid'))}
        },
        onClose:code=>{
          clearTimeout(silence);clearTimeout(limit);clearInterval(heartbeat);stopping.removeEventListener('abort',stop)
          if(failure)reject(failure)
          else if(code!==0 || capturedAt===undefined)reject(Error('shared_effect_unverified'))
          else resolve({capturedAt})
        }})
      const silence=setTimeout(()=>fail(Error('shared_effect_timeout')),CAPTURE_SILENCE_MS)
      const limit=setTimeout(()=>fail(Error('stage_ceiling')),CAPTURE_LIMIT_MS)
      const heartbeat=setInterval(()=>{
        if(failure)return
        if(Date.now()-ownedAt>=CAPTURE_LEASE_MS)return fail(Error('shared_lease_lost'))
        if(checking)return
        checking=true
        const askedAt=Date.now()
        // A database that is briefly away is asked again at the next beat, while the lease of the last proof still stands.
        assertOwned().then(()=>{ownedAt=askedAt},(error:Error)=>{if(!isTransientDatabaseError(error))fail(error)}).finally(()=>{checking=false})
      },CAPTURE_HEARTBEAT_MS)
      const stop=()=>fail(stopping.reason)
      stopping.addEventListener('abort',stop,{once:true})
    })
  }
  const closeFounding:NonNullable<SharedFencedAdapter['closeFounding']>=async raw=>{
    const proof={binding:foundingExecutionBindingSchema.parse(raw.binding),grant:foundingExecutionGrantSchema.parse(raw.grant)}
    const execution=await readFoundingExecution(pool,proof.binding.job_id)
    if(!execution?.grant || !sameExecutionBinding(execution.binding,proof.binding) || !sameExecutionGrant(execution.grant,proof.grant))throw Error('founding_execution_identity')
    const stored=await pool.query(`SELECT j.*,o.host FROM shared_jobs j JOIN shared_onboardings o ON o.job_id=j.id WHERE j.id=$1`,[proof.binding.job_id])
    const row=stored.rows[0],b=proof.binding
    if(!row || !executionNamesJob(b,row,row.host))throw Error('founding_execution_identity')
    const job=bindJob(row.payload)
    if(signal.aborted)throw Error('shared_worker_stopping')
    const schema=z.strictObject({closed:z.literal(true),receipt_id:z.uuid().refine(value=>value===value.toLowerCase()),foundingExecution:z.strictObject({binding:foundingExecutionBindingSchema,grant:foundingExecutionGrantSchema})})
    return new Promise((resolve,reject)=>{
      let result:z.infer<typeof schema>|undefined,failed=false
      const fail=()=>{if(!failed){failed=true;channel.stop()}}
      const channel=openEffectChannel({config,effect:'odoo_effect',request:{action:'close_founding',job,businessKey:businessKey(job),payloadDigest:payloadDigest(job),controlTenantId:b.control_tenant_id,host:b.host,attemptId:b.attempt_id,fence:b.fence,foundingExecution:proof},
        onFault:fail,
        onLine:line=>{
          try{
            if(failed || result)throw Error('duplicate_receipt')
            const message=z.strictObject({result:schema}).parse(JSON.parse(line))
            if(!sameExecutionBinding(message.result.foundingExecution.binding,b) || !sameExecutionGrant(message.result.foundingExecution.grant,proof.grant))throw Error('receipt_mismatch')
            result=message.result
          }catch{fail()}
        },
        onClose:code=>{clearTimeout(timer);signal.removeEventListener('abort',fail);if(failed || code!==0 || !result)reject(Error('founding_execution_close_unverified'));else resolve(result)},
      })
      const timer=setTimeout(fail,EFFECT_SILENCE_MS)
      signal.addEventListener('abort',fail,{once:true})
    })
  }
  const cleanUpProvision:NonNullable<SharedFencedAdapter['cleanUpProvision']>=async({job,attemptId,fence,controlTenantId,host,foundingExecution:proof,assertOwned})=>{
    const result=await permitExecute(PROVISION_CLEANUP_EFFECT,{action:'clean_up',job,businessKey:businessKey(job),payloadDigest:payloadDigest(job),attemptId,fence,controlTenantId,host,
      ...(proof?{foundingExecution:{binding:proof.binding,grant:proof.grant}}:{})},assertOwned)
    if(!cleanUpResultSchema.safeParse(result).success)throw Error('shared_protocol_invalid')
  }
  return {
    getFoundingRetryEligibility:config.founding?retrySource?.getFoundingRetryEligibility:undefined,
    foundingExecution,closeFounding,cleanUpProvision,
    subscriptionRunner,observeSubscription,observeUsage,
    observeRestoreSubscription,reconcileBackup,capture,
    async observe(job,onFailure){
      try{return sharedObservationSchema.parse(await execute(job,'observe'))}catch(error){onFailure?.(error);return {state:'unknown'}}
    },
    async applyFenced(input){
      try{
        await input.assertOwned()
        const result=await execute(input.job,'apply',input)
        if(!result || typeof result!=='object' || (result as {applied?:unknown}).applied!==true)throw Error('shared_effect_unverified')
        await input.assertOwned()
        if(input.job.operation==='backup')await recordOdooBackup(pool,runtime,input.job,input)
      }catch(error){
        if(input.foundingExecution)await markFoundingExecutionClosing(pool,input.foundingExecution)
        // A failed or killed attempt may have left its plaintext directory behind: a reconcile sweeps it. Best
        // effort; the job reports the original failure. A refusal that ran no effect is left alone (see `reconcileAfterFailure`).
        if(reconcileAfterFailure(input.job.operation,error))await reconcileBackup(input.job,input.attemptId).catch(()=>undefined)
        throw error
      }
    },
    async setAdminPassword(input){return adminPasswordRunner(input,signal)},
    async setTenantStatus(input){return tenantStatusRunner(input)},
  }
}

/** A failed recheck (unreadable or erroring) is retried this many times (backing off) before the onboarding is quarantined for a vendor. */
const RECHECK_MAX_UNREADABLE_ATTEMPTS=5
/** The first retry waits this long; every further consecutive failure doubles it (30s, 60s, 120s, 240s). */
const RECHECK_BACKOFF_BASE_SECONDS=30
export type ReconcileLog=(message:string,error?:unknown)=>void

/** An integrity mismatch that waiting cannot heal: the candidate is quarantined at once under its own code. */
class OnboardingIntegrityError extends Error {
  constructor(readonly code:'tenant_binding_mismatch'|'shared_verification_lost'|'shared_activation_state_changed'){super(code)}
}
type QuarantineCode='readiness_recheck_failed'|'readiness_recheck_unreadable'|'readiness_recheck_errored'|OnboardingIntegrityError['code']|`founding_execution_${string}`
/** The columns of `shared_onboardings` and its verified job that one reconcile pass reads. */
type OnboardingCandidate={request_id:string;control_tenant_id:string;job_id:string;job_digest:string;issuer:string;actor_uid:number|string;host:string;recheck_failures:number;payload:SharedJob;source_owned?:boolean;founding_sha256?:string|null;stage?:string}
const requiresFoundingExecution=(row:OnboardingCandidate)=>Boolean(row.source_owned || row.founding_sha256 || (row.payload.operation==='provision' && row.payload.foundingSha256))

async function requirePublishedOnboarding(path:string,row:Pick<OnboardingCandidate,'host'>,job:SharedJob){
  const published=await readCompletedRegistry(path)
  if(!published?.targets.some(target=>target.enabled && target.host===row.host && target.tenantId===job.binding.tenantId && target.database===job.binding.database && target.filestore===job.binding.filestore && target.registryRevision===job.binding.registryRevision+1))throw Error('founding_execution_route_unverified')
}

/** Quarantine this candidate once; it cannot occupy every future LIMIT batch.
 * No catch here: an unexpected DB/programming error reaches `reconcileOdooOnboardings`, which logs it with its stack. */
async function quarantineOnboarding(pool:Pool,row:Pick<OnboardingCandidate,'request_id'|'control_tenant_id'>,errorCode:QuarantineCode){
  await transaction(pool,async client=>{
    await client.query("UPDATE shared_onboardings SET stage='needs_intervention',error_code=$2 WHERE request_id=$1 AND stage IN ('queued','verifying','activating')",[row.request_id,errorCode])
    await client.query("UPDATE tenants SET status='needs_intervention' WHERE id=$1 AND status<>'active'",[row.control_tenant_id])
  })
}

/** The one place a candidate is held back: stores `failures` and waits RECHECK_BACKOFF_BASE_SECONDS, doubled per failure. */
async function holdBack(pool:Pool,row:Pick<OnboardingCandidate,'request_id'>,failures:number){
  await pool.query("UPDATE shared_onboardings SET recheck_failures=$2,recheck_after=clock_timestamp()+$3*interval '1 second' WHERE request_id=$1 AND stage IN ('queued','verifying','activating')",[row.request_id,failures,RECHECK_BACKOFF_BASE_SECONDS*2**(Math.max(failures,1)-1)])
}

/** Counts one more failed recheck: the candidate backs off, and the failure that reaches the bound quarantines it under `errorCode`. */
async function countRecheckFailure(pool:Pool,row:OnboardingCandidate,errorCode:QuarantineCode){
  const failures=row.recheck_failures+1
  if(failures>=RECHECK_MAX_UNREADABLE_ATTEMPTS)await quarantineOnboarding(pool,row,errorCode)
  else await holdBack(pool,row,failures)
}

/** Route publication is deliberately AFTER durable physical verification. It
 * has its own resumable stage; job binding revision remains the creation one.
 * An observation that is `unknown` could not read Odoo (a transient failure): the candidate waits for a later tick,
 * and only repeated failure quarantines it. An observed mismatch quarantines at once.
 * An unexpected error in one candidate is logged with its stack and does not stop the others in the batch. It counts as a
 * failed recheck (backoff, then quarantine as `readiness_recheck_errored`), a known integrity mismatch quarantines at once,
 * and a transient database error only backs the candidate off without counting. */
export async function reconcileOdooOnboardings(pool:Pool,config:Config,adapter:SharedFencedAdapter,log:ReconcileLog){
  const candidates=await pool.query(`SELECT o.request_id,o.control_tenant_id,o.job_id,o.job_digest,o.issuer,o.actor_uid,o.host,o.recheck_failures,o.founding_sha256,o.stage,j.payload,
    ${billingSourceFeedsSql('o.control_tenant_id')} AS source_owned FROM shared_onboardings o JOIN shared_jobs j ON j.id=o.job_id
    WHERE j.state='verified' AND (o.stage IN ('queued','verifying','activating') OR (o.stage='active' AND EXISTS(SELECT 1 FROM billing_source_founding_executions execution WHERE execution.job_id=j.id AND execution.state='delivered'))) AND (o.recheck_after IS NULL OR o.recheck_after<=clock_timestamp())
    ORDER BY o.created_at LIMIT 10`)
  for(const row of candidates.rows){
    try{await reconcileCandidate(pool,config,adapter,row)}
    catch(error){
      // One candidate's unexpected failure (stack included) must not stop the rest of the batch or the worker pass.
      log(`onboarding reconcile failed for ${row.request_id}`,error)
      try{
        if(requiresFoundingExecution(row)){
          const attempt=await readFoundingExecution(pool,row.job_id)
          if(attempt)await markFoundingExecutionClosing(pool,{binding:attempt.binding})
          await quarantineOnboarding(pool,row,error instanceof Error && error.message.startsWith('founding_execution_')?error.message as `founding_execution_${string}`:'founding_execution_activation_refused')
        }
        else if(error instanceof OnboardingIntegrityError)await quarantineOnboarding(pool,row,error.code)
        else if(isTransientDatabaseError(error))await holdBack(pool,row,row.recheck_failures)
        else await countRecheckFailure(pool,row,'readiness_recheck_errored')
      }catch(recordError){log(`onboarding reconcile could not record the failure for ${row.request_id}`,recordError)}
    }
  }
}

async function reconcileCandidate(pool:Pool,config:Config,adapter:SharedFencedAdapter,row:OnboardingCandidate){
  const job=row.payload as SharedJob
  const actor=provisioningActor(config,row)
  const sourceRequired=requiresFoundingExecution(row)
  const source=adapter.foundingExecution?{foundingExecution:adapter.foundingExecution}:undefined
  if(sourceRequired && !source)throw Error('founding_execution_unavailable')
  let execution=sourceRequired?await readFoundingExecution(pool,row.job_id):undefined
  const proof=execution?.grant?{binding:execution.binding,grant:execution.grant}:undefined
  if(sourceRequired && (!proof || !execution || !['consumed','publishing','delivered'].includes(execution.state)
    || proof.binding.job_id!==row.job_id || proof.binding.request_id!==row.request_id || proof.binding.control_tenant_id!==row.control_tenant_id
    || proof.binding.payload_digest!==row.job_digest || proof.binding.host!==row.host || job.operation!=='provision' || proof.binding.founding_digest!==job.foundingSha256))throw Error('founding_execution_unconfirmed')
  const observed=sharedObservationSchema.parse(await adapter.observe(job))
  if(observed.state==='unknown'){
    if(sourceRequired)throw Error('founding_execution_unverified')
    await countRecheckFailure(pool,row,'readiness_recheck_unreadable')
    return
  }
  if(observed.state!=='present' || !observed.verified || observed.payloadDigest!==row.job_digest || observed.businessKey!==businessKey(job) || (['tenantId','database','filestore','registryRevision'] as const).some(field=>observed.binding[field]!==job.binding[field])) {
    if(sourceRequired)throw Error('founding_execution_unverified')
    await quarantineOnboarding(pool,row,'readiness_recheck_failed')
    return
  }
  if(proof && row.stage==='active'){
    if(execution!.state!=='delivered')throw Error('founding_execution_unconfirmed')
    await withFoundingPublicationLock(pool,config.tenantRegistryPath!,async()=>{
      await requirePublishedOnboarding(config.tenantRegistryPath!,row,job)
      const acknowledged=await confirmFoundingExecution(pool,source!,proof)
      await transaction(pool,client=>requireFoundingExecutionConfirmation(client,acknowledged))
    })
    return
  }
  await transaction(pool,async client=>{
    if(proof)await assertFoundingExecutionCurrent(client,proof,execution!.state==='delivered'?'deliver':'publish')
    await requireOnboardingAuthority(client,actor)
    await requireJobAuthority(client,row.control_tenant_id,actor)
    const verified=await client.query("SELECT 1 FROM shared_jobs WHERE id=$1 AND state='verified' AND payload_digest=$2 AND receipt->>'payloadDigest'=$2 FOR SHARE",[row.job_id,row.job_digest])
    if(!verified.rowCount)throw new OnboardingIntegrityError('shared_verification_lost')
    await client.query("UPDATE shared_onboardings SET stage='activating',error_code=NULL,recheck_failures=0,recheck_after=NULL WHERE request_id=$1 AND stage IN ('queued','verifying','activating')",[row.request_id])
  })
  if(await lstat(`${config.tenantRegistryPath}.pending`).catch(()=>null)){
    const pendingTarget=(await pool.query('SELECT enabled,registry_revision::float8 AS revision FROM shared_registry_bindings WHERE control_tenant_id=$1',[row.control_tenant_id])).rows[0]
    let recovery:FoundingExecutionPermit|undefined
    if(proof && pendingTarget?.enabled){
      if(pendingTarget.revision!==job.binding.registryRevision+1)throw new OnboardingIntegrityError('tenant_binding_mismatch')
      recovery=await completeFoundingExecution(pool,source!,proof,`https://${row.host}`)
    }
    await recoverRegistry(pool,config.tenantRegistryPath!,actor,'Resume verified route publication',recovery)
    if(proof)execution=await readFoundingExecution(pool,row.job_id)
  }
  const binding=await pool.query('SELECT enabled,registry_revision::float8 AS revision FROM shared_registry_bindings WHERE control_tenant_id=$1',[row.control_tenant_id])
  let confirmation:FoundingExecutionPermit|undefined
  // Lock the current onboarding before deciding: a concurrent reconciler's
  // quarantine must never be overwritten by this candidate's stale readback.
  // External Odoo observation stays outside control-plane transactions.
  const finalize=async()=>{
    const finalized=await transaction(pool,async client=>{
      if(proof){
        if(!confirmation)throw Error('founding_execution_unconfirmed')
        await requireFoundingExecutionPublication(client,confirmation,true)
      }
      const current=await client.query('SELECT stage,job_id,job_digest FROM shared_onboardings WHERE request_id=$1 FOR UPDATE',[row.request_id])
      if(!current.rowCount || current.rows[0].stage!=='activating')return false
      if(current.rows[0].job_id!==row.job_id || current.rows[0].job_digest!==row.job_digest)throw new OnboardingIntegrityError('shared_activation_state_changed')
      await requireOnboardingAuthority(client,actor)
      await requireJobAuthority(client,row.control_tenant_id,actor)
      if(proof){
        await requirePublishedOnboarding(config.tenantRegistryPath!,row,job)
      }
      const verified=await client.query(`SELECT j.id FROM shared_jobs j JOIN shared_registry_bindings b ON b.control_tenant_id=j.control_tenant_id
        WHERE j.id=$1 AND j.control_tenant_id=$2 AND j.state='verified' AND j.payload_digest=$3
        AND j.receipt->>'payloadDigest'=$3 AND j.receipt->>'status'='verified'
        AND b.enabled=true AND b.tenant_id=$4 AND b.database_name=$5 AND b.filestore=$6 AND b.registry_revision=$7
        FOR SHARE OF j,b`,[row.job_id,row.control_tenant_id,row.job_digest,job.binding.tenantId,job.binding.database,job.binding.filestore,job.binding.registryRevision+1])
      if(!verified.rowCount)throw new OnboardingIntegrityError('shared_verification_lost')
      // The last observation is behind this: the founding payload goes in the update that activates.
      const activated=await client.query("UPDATE shared_onboardings SET stage='active',error_code=NULL,founding=NULL WHERE request_id=$1 AND stage='activating' AND job_id=$2 AND job_digest=$3 RETURNING request_id",[row.request_id,row.job_id,row.job_digest])
      if(activated.rowCount!==1)throw new OnboardingIntegrityError('shared_activation_state_changed')
      // A provisioned database starts active: the worker asserts the tenant's status again.
      await forgetPushedStatus(client,row.control_tenant_id)
      await client.query("UPDATE tenants SET status='active',policy_revision=1,desired_policy=$2,observed_policy=$2,health_checked_at=clock_timestamp() WHERE id=$1",[row.control_tenant_id,job.operation==='provision'?job.policy.features:null])
      return true
    })
    if(proof){
      if(!finalized)throw Error('founding_execution_unconfirmed')
      await requirePublishedOnboarding(config.tenantRegistryPath!,row,job)
      const acknowledged=await confirmFoundingExecution(pool,source!,proof)
      await transaction(pool,client=>requireFoundingExecutionConfirmation(client,acknowledged))
    }
  }
  if(!binding.rows[0].enabled){
    if(binding.rows[0].revision!==job.binding.registryRevision)throw new OnboardingIntegrityError('tenant_binding_mismatch')
    const state=await pool.query('SELECT revision::float8 AS revision FROM shared_registry_state WHERE singleton=true')
    const permit=proof?(execution!.state==='delivered'?await completeFoundingExecution(pool,source!,proof,`https://${row.host}`):await publishFoundingExecution(pool,source!,proof)):undefined
    await publishRegistryMutation(pool,config.tenantRegistryPath!,actor,{controlTenantId:row.control_tenant_id,expectedSnapshotRevision:state.rows[0].revision,target:{...job.binding,host:row.host,enabled:true,registryRevision:job.binding.registryRevision+1},reason:'Activate independently verified Odoo tenant'},permit?{founding:{permit,confirm:async()=>{confirmation=await completeFoundingExecution(pool,source!,proof!,`https://${row.host}`);return confirmation},onPublished:finalize}}:{})
    if(proof)return
  }else if(binding.rows[0].revision!==job.binding.registryRevision+1)throw new OnboardingIntegrityError('tenant_binding_mismatch')
  else if(proof){
    if(execution!.state!=='delivered')throw Error('founding_execution_unconfirmed')
    await withFoundingPublicationLock(pool,config.tenantRegistryPath!,async()=>{
      await requirePublishedOnboarding(config.tenantRegistryPath!,row,job)
      confirmation=await completeFoundingExecution(pool,source!,proof,`https://${row.host}`)
      await finalize()
    })
    return
  }
  await finalize()
}
