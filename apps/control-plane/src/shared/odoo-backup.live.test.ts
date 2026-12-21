// Parent-only execution against a dedicated loopback control scratch database.
import {beforeAll,afterAll,describe,it,expect} from 'vitest'
import {Pool} from 'pg'
import {randomUUID,createHash} from 'node:crypto'
import {mkdtemp,mkdir,writeFile,realpath,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {migrate} from '../db.js'
import {approveOdooRestore,resolveOdooBackupAuthority} from './odoo-backup.js'
import {enqueueSharedJob} from './job-store.js'
import {businessKey,payloadDigest} from './provisioning.js'
import type {SharedRuntimeConfig} from './runtime-config.js'
import type {SharedJob} from '@liwan/commercial-contracts/shared'
import { vendorAccount } from '../__tests__/helpers/vendor-session.js'
import { vendorActorIssuer } from '../admin-auth/grants.js'
const url=process.env.CONTROL_TEST_DATABASE_URL
if(url){const u=new URL(url);if(!['localhost','127.0.0.1','::1'].includes(u.hostname)||!/^liwan_control_scratch_[a-z0-9]+$/.test(u.pathname.slice(1)))throw Error('isolated control test database required')}
describe.skipIf(!url)('real Odoo backup/restore authority (live PostgreSQL)',()=>{
 const pool=new Pool({connectionString:url,max:4}),tenant=randomUUID(),backupId=randomUUID(),jobId=randomUUID(),issuer=vendorActorIssuer('odoo-backup-'+randomUUID()),actor={issuer,actorUid:7}
 const db='liwan_scratch_'+randomUUID().replaceAll('-',''),binding={tenantId:'t'+tenant.replaceAll('-',''),database:db,filestore:db,registryRevision:1}
 const job:SharedJob={schemaVersion:1,operation:'backup',requestId:backupId,binding}
 let root='',runtime:SharedRuntimeConfig
 beforeAll(async()=>{
  await migrate(pool);root=await realpath(await mkdtemp(join(tmpdir(),'liwan-real-backup-')))
  runtime={schemaVersion:1,projectName:'liwan-saas-test-backup',composeFile:join(root,'compose.yml'),envFile:join(root,'compose.env'),stateDir:root,domainSuffix:'saas.accept.liwan.test'}
  await vendorAccount(pool,['operations'],7)
  await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Real authority fixture','saas','shared_managed',$2,true)",[tenant,'fixture-'+tenant])
  await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)',[tenant,binding.tenantId,binding.tenantId+'.invalid',db])
  const receipt={schemaVersion:1,operation:'backup',binding,businessKey:businessKey(job),payloadDigest:payloadDigest(job),attemptId:randomUUID(),sequence:3,status:'verified'}
  await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,receipt) VALUES($1,$2,$3,$4,$5,$6,7,'Real fixture','verified',$7)",[jobId,tenant,businessKey(job),job,payloadDigest(job),issuer,receipt])
  const stamp='2026-10-01T000000Z'
  const manifest={format:'odoo-pg-bucket-v4',tenant:binding.tenantId,kind:'candidate',captured_at:stamp,plaintext_sha256:'e'.repeat(64),ciphertext_sha256:'f'.repeat(64),plaintext_bytes:4096,ciphertext_bytes:4128,database_sha256:'a'.repeat(64),contents_sha256:'b'.repeat(64),contents_object_count:1,contents_object_bytes:64,attachment_count:3,database_bytes:8192,key_id:'k2',cipher:'aes-256-cbc-pbkdf2',consistency:'SNAPSHOT',authentication_tag:'9'.repeat(64)}
  const directory=join(root,'backups',backupId),capture=join(directory,'store',binding.tenantId,'candidate',stamp);await mkdir(capture,{recursive:true});const bytes=JSON.stringify(manifest);await writeFile(join(capture,'manifest.json'),bytes)
  await writeFile(join(directory,'reservation.json'),JSON.stringify({digest:payloadDigest(job),attemptId:randomUUID(),sourceImageId:'sha256:'+'c'.repeat(64),postgresImageId:'sha256:'+'d'.repeat(64)}))
  await pool.query("INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by) VALUES($1,$2,$3,$4,$4,$5,$6,$7,$8,'verified',$9)",[backupId,tenant,binding.tenantId,db,manifest,manifest.database_sha256,manifest.contents_sha256,directory,issuer])
  await pool.query("INSERT INTO shared_odoo_backups(backup_id,job_id,manifest_sha256,source_registry_revision) VALUES($1,$2,$3,1)",[backupId,jobId,createHash('sha256').update(bytes).digest('hex')])
 })
 afterAll(async()=>{await pool.end();if(root)await rm(root,{recursive:true,force:true})})
 it('binds a single queue job to one immutable new target and consumes approval once',async()=>{
  const approval=await approveOdooRestore(pool,runtime,actor,tenant,{backup_id:backupId,reason:'Test isolated restore'})
  const input={schemaVersion:1,requestId:randomUUID(),operation:'restore',approvalId:approval.approval_id}
  const queued=await enqueueSharedJob(pool,tenant,actor,input,'Restore fixture')
  const stored=(await pool.query('SELECT payload FROM shared_jobs WHERE id=$1',[queued.id])).rows[0].payload as SharedJob
  const authority=await resolveOdooBackupAuthority(pool,runtime,stored,{starting:true})
  expect(authority).toHaveProperty('targetDatabase');expect(authority).toHaveProperty('backupId',backupId)
  await expect(enqueueSharedJob(pool,tenant,actor,{...input,requestId:randomUUID()},'Second request refused')).rejects.toThrow('shared_restore_approval_unavailable')
  await pool.query('UPDATE shared_restore_approvals SET consumed_at=clock_timestamp() WHERE id=$1',[approval.approval_id])
  await expect(resolveOdooBackupAuthority(pool,runtime,stored,{starting:true})).rejects.toThrow('shared_restore_approval_unavailable')
  await expect(pool.query('UPDATE shared_restore_approvals SET consumed_at=NULL WHERE id=$1',[approval.approval_id])).rejects.toThrow('already consumed')
  await expect(pool.query('DELETE FROM shared_odoo_restore_targets WHERE approval_id=$1',[approval.approval_id])).rejects.toThrow('permanent')
  await expect(pool.query("UPDATE shared_odoo_restore_targets SET target_database=$2 WHERE approval_id=$1",[approval.approval_id,'liwan_scratch_'+randomUUID().replaceAll('-','')])).rejects.toThrow('append only')
 })
 it('records who approved on the approval row, keeps it immutable, and reads an older row without one',async()=>{
  const approval=await approveOdooRestore(pool,runtime,actor,tenant,{backup_id:backupId,reason:'Record the approver'})
  const row=(await pool.query('SELECT approved_by FROM shared_restore_approvals WHERE id=$1',[approval.approval_id])).rows[0]
  expect(row.approved_by).toBe('account:7')
  expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='shared_odoo_restore.approved' AND subject=$1",[approval.approval_id])).rows[0].n).toBe(1)
  await expect(pool.query("UPDATE shared_restore_approvals SET approved_by='account:8' WHERE id=$1",[approval.approval_id])).rejects.toThrow('identity is immutable')
  const older=randomUUID(),target='liwan_scratch_'+randomUUID().replaceAll('-','')
  await pool.query("INSERT INTO shared_restore_approvals(id,backup_id,control_tenant_id,target_database,reason,expires_at) VALUES($1,$2,$3,$4,'Before the approver column',clock_timestamp()+interval '1 hour')",[older,backupId,tenant,target])
  expect((await pool.query('SELECT approved_by FROM shared_restore_approvals WHERE id=$1',[older])).rows[0].approved_by).toBeNull()
 })
 it('rejects registry publication into a permanently reserved restore target',async()=>{
  const approval=await approveOdooRestore(pool,runtime,actor,tenant,{backup_id:backupId,reason:'Reserve new target'})
  const target=(await pool.query('SELECT target_database FROM shared_odoo_restore_targets WHERE approval_id=$1',[approval.approval_id])).rows[0].target_database
  const other=randomUUID();await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Collision fixture','saas','shared_managed',$2,true)",[other,'fixture-'+other])
  await expect(pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,false,1)',[other,'t'+other.replaceAll('-',''),'t'+other+'.invalid',target])).rejects.toThrow('permanently reserved')
 })
 it('rejects a synthetic backup without real metadata even if its manifest has the expected shape',async()=>{
  const synthetic=randomUUID(),dir=join(root,'backups',synthetic)
  await (await import('node:fs/promises')).cp(join(root,'backups',backupId),dir,{recursive:true})
  await pool.query("INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by) VALUES($1,$2,$3,$4,$4,'{}',$5,$6,$7,'verified',$8)",[synthetic,tenant,binding.tenantId,db,'a'.repeat(64),'b'.repeat(64),dir,issuer])
  await expect(approveOdooRestore(pool,runtime,actor,tenant,{backup_id:synthetic,reason:'Reference artifact refused'})).rejects.toThrow('shared_backup_unavailable')
 })
 it('refuses an artifact that changed or that another job reserved',async()=>{
  const directory=join(root,'backups',backupId),path=join(directory,'store',binding.tenantId,'candidate','2026-10-01T000000Z','manifest.json')
  const {readFile}=await import('node:fs/promises'),original=await readFile(path,'utf8'),reservation=await readFile(join(directory,'reservation.json'),'utf8')
  await writeFile(join(directory,'reservation.json'),JSON.stringify({...JSON.parse(reservation),digest:'0'.repeat(64)}))
  await expect(approveOdooRestore(pool,runtime,actor,tenant,{backup_id:backupId,reason:'Another job reserved it'})).rejects.toThrow('shared_artifact_mismatch')
  await writeFile(join(directory,'reservation.json'),reservation)
  await writeFile(path,original.replace('"contents_object_count":1','"contents_object_count":2'))
  await expect(approveOdooRestore(pool,runtime,actor,tenant,{backup_id:backupId,reason:'Changed manifest'})).rejects.toThrow('shared_backup_unavailable')
  await writeFile(path,original)
 })
 it('approves a second verified backup, and refuses it once its record is retired',async()=>{
  const retired=randomUUID(),retiredJobId=randomUUID(),dir=join(root,'backups',retired),other:SharedJob={schemaVersion:1,operation:'backup',requestId:retired,binding}
  const {cp,readFile}=await import('node:fs/promises');await cp(join(root,'backups',backupId),dir,{recursive:true})
  await writeFile(join(dir,'reservation.json'),JSON.stringify({...JSON.parse(await readFile(join(dir,'reservation.json'),'utf8')),digest:payloadDigest(other)}))
  const bytes=await readFile(join(dir,'store',binding.tenantId,'candidate','2026-10-01T000000Z','manifest.json'))
  const receipt={schemaVersion:1,operation:'backup',binding,businessKey:businessKey(other),payloadDigest:payloadDigest(other),attemptId:randomUUID(),sequence:3,status:'verified'}
  await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,receipt) VALUES($1,$2,$3,$4,$5,$6,7,'Second fixture','verified',$7)",[retiredJobId,tenant,businessKey(other),other,payloadDigest(other),issuer,receipt])
  await pool.query("INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by) VALUES($1,$2,$3,$4,$4,'{}',$5,$6,$7,'verified',$8)",[retired,tenant,binding.tenantId,db,'a'.repeat(64),'b'.repeat(64),dir,issuer])
  await pool.query("INSERT INTO shared_odoo_backups(backup_id,job_id,manifest_sha256,source_registry_revision) VALUES($1,$2,$3,1)",[retired,retiredJobId,createHash('sha256').update(bytes).digest('hex')])
  expect(await approveOdooRestore(pool,runtime,actor,tenant,{backup_id:retired,reason:'Before the record is retired'})).toHaveProperty('approval_id')
  const client=await pool.connect()
  try{
   await client.query('BEGIN');await client.query('ALTER TABLE shared_backups DISABLE TRIGGER shared_backups_immutable')
   await client.query("UPDATE shared_backups SET purged_at=clock_timestamp(),artifact_path=NULL,snapshot='{}'::jsonb WHERE id=$1",[retired])
   await client.query('ALTER TABLE shared_backups ENABLE TRIGGER shared_backups_immutable');await client.query('COMMIT')
  }finally{client.release()}
  await expect(approveOdooRestore(pool,runtime,actor,tenant,{backup_id:retired,reason:'Retired record'})).rejects.toThrow('shared_backup_unavailable')
 })
 it.each(['consumed','expired'])('replays only the exact verified request after approval is %s',async(state)=>{
  // Persist a historical verified effect directly: this fixture tests enqueue
  // replay, not physical receipt production, and never runs application SQL.
  const approval=randomUUID(),requestId=randomUUID(),restoredJobId=randomUUID(),target='liwan_scratch_'+randomUUID().replaceAll('-','')
  await pool.query(`INSERT INTO shared_restore_approvals(id,backup_id,control_tenant_id,target_database,reason,expires_at,consumed_at)
   VALUES($1,$2,$3,$4,'Historical effect',clock_timestamp()+$5::interval,CASE WHEN $6 THEN clock_timestamp() ELSE NULL END)`,[approval,backupId,tenant,target,state==='expired'?'-1 second':'1 hour',state==='consumed'])
  await pool.query('INSERT INTO shared_odoo_restore_targets(approval_id,backup_id,control_tenant_id,target_database,source_binding,runtime_scope) VALUES($1,$2,$3,$4,$5,$6)',[approval,backupId,tenant,target,binding,runtime.projectName])
  const restored:SharedJob={schemaVersion:1,operation:'restore',requestId,binding,approvalId:approval,backup:{schemaVersion:1,backupId,binding,databaseSha256:'a'.repeat(64),filestoreSha256:'b'.repeat(64),consistency:'verified'}}
  const receipt={schemaVersion:1,operation:'restore',binding,businessKey:businessKey(restored),payloadDigest:payloadDigest(restored),attemptId:randomUUID(),sequence:3,status:'verified'}
  await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,receipt) VALUES($1,$2,$3,$4,$5,$6,7,'Historical verified effect','verified',$7)",[restoredJobId,tenant,businessKey(restored),restored,payloadDigest(restored),issuer,receipt])
  const input={schemaVersion:1,operation:'restore',requestId,approvalId:approval}
  expect(await enqueueSharedJob(pool,tenant,actor,input,'Authenticated replay')).toEqual({id:restoredJobId,state:'verified',replay:true})
  await vendorAccount(pool,['operations'],8)
  await expect(enqueueSharedJob(pool,tenant,{issuer,actorUid:8},input,'Other operator')).rejects.toThrow('shared_replay_forbidden')
  await expect(enqueueSharedJob(pool,tenant,actor,{...input,requestId:randomUUID()},'Different request')).rejects.toThrow('shared_restore_approval_unavailable')
  await expect(enqueueSharedJob(pool,tenant,actor,{...input,approvalId:randomUUID()},'Different approval')).rejects.toThrow('shared_restore_approval_unavailable')
  await expect(enqueueSharedJob(pool,tenant,actor,{...input,backup:restored.backup},'Injected payload')).rejects.toThrow()
 })
 it('rejects foreign tenant and revoked operator approvals without reserving targets',async()=>{
  await expect(approveOdooRestore(pool,runtime,actor,randomUUID(),{backup_id:backupId,reason:'Foreign approval'})).rejects.toThrow('tenant_operations_unavailable')
  await pool.query("UPDATE vendor_accounts SET status='disabled' WHERE id=7")
  await expect(approveOdooRestore(pool,runtime,actor,tenant,{backup_id:backupId,reason:'Revoked approval'})).rejects.toThrow('shared_job_forbidden')
 })
})
