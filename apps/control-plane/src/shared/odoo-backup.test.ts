import {describe,it,expect} from 'vitest'
import { validateRealBackupManifest, realRestoreHost } from './odoo-backup.js'
const binding={tenantId:'alpha',database:'liwan_scratch_'+'a'.repeat(32),filestore:'liwan_scratch_'+'a'.repeat(32),registryRevision:2}
const id='687674dc-5789-4a99-b151-12d69f010cc3'
const stamp='2026-10-01T000000Z',digest='a'.repeat(64)
const manifest={format:'odoo-pg-bucket-v4',tenant:binding.tenantId,kind:'candidate',captured_at:stamp,plaintext_sha256:'b'.repeat(64),ciphertext_sha256:'c'.repeat(64),plaintext_bytes:4096,ciphertext_bytes:4128,database_sha256:'d'.repeat(64),contents_sha256:'e'.repeat(64),contents_object_count:2,contents_object_bytes:512,attachment_count:3,database_bytes:8192,key_id:'k2',cipher:'aes-256-cbc-pbkdf2',consistency:'SNAPSHOT',authentication_tag:'f'.repeat(64)}
const reservation={digest,attemptId:id,sourceImageId:'sha256:'+'d'.repeat(64),postgresImageId:'sha256:'+'e'.repeat(64)}
const expected={binding,payloadDigest:digest}
describe('real backup authority',()=>{
 it('accepts the one package manifest and rejects another format, kind, consistency word or tenant',()=>{
  expect(validateRealBackupManifest({manifest,reservation},expected).format).toBe('odoo-pg-bucket-v4')
  for(const change of [{format:'reference'},{kind:'hourly'},{consistency:'verified'},{cipher:'rot13'},{authentication_tag:undefined},{contents_sha256:undefined},{key_id:undefined},{key_id:'K 2'},{extra:1}])
   expect(()=>validateRealBackupManifest({manifest:{...manifest,...change},reservation},expected)).toThrow()
  expect(()=>validateRealBackupManifest({manifest,reservation},{...expected,binding:{...binding,tenantId:'beta'}})).toThrow('shared_artifact_mismatch')
 })
 it.each(['odoo-pg-bucket-v2','odoo-pg-bucket-v3'])('names the retired format %s before it reads the rest of the manifest',format=>{
  expect(()=>validateRealBackupManifest({manifest:{format},reservation},expected)).toThrow('backup_format_retired')
 })
 it('rejects an artifact reserved for another job, or one without a complete reservation',()=>{
  expect(()=>validateRealBackupManifest({manifest,reservation},{...expected,payloadDigest:'9'.repeat(64)})).toThrow('shared_artifact_mismatch')
  expect(()=>validateRealBackupManifest({manifest,reservation:{digest,attemptId:id}},expected)).toThrow()
  expect(()=>validateRealBackupManifest({manifest,reservation:undefined},expected)).toThrow()
 })
 it('derives restore host only from a valid approval ID',()=>{
  expect(realRestoreHost(id,'saas.accept.liwan.test')).toBe('r687674dc57894a99b15112d69f010cc3.restore.saas.accept.liwan.test')
  expect(()=>realRestoreHost('../escape','saas.accept.liwan.test')).toThrow()
 })
})

it('public progress whitelists identities and never returns internal artifact or credential fields',async()=>{
 const {odooJobProgress}=await import('./odoo-backup.js')
 const pool={query:async()=>({rowCount:1,rows:[{id,state:'verified',operation:'backup',backup_id:id,artifact_path:'/private/backup',snapshot:{password:'secret'},receipt:{internal:'data'}}]})} as any
 expect(await odooJobProgress(pool,id,id)).toEqual({id,state:'verified',operation:'backup',backupId:id})
})

it('records a verified backup as created by account:<id>, the one audit spelling of a vendor actor', async () => {
  const { mkdtemp, mkdir, writeFile, rm, realpath } = await import('node:fs/promises')
  const { tmpdir } = await import('node:os')
  const { join } = await import('node:path')
  const { payloadDigest } = await import('./provisioning.js')
  const { recordOdooBackup } = await import('./odoo-backup.js')
  const { vendorActorIssuer } = await import('../admin-auth/grants.js')
  const job = { schemaVersion: 1, operation: 'backup', requestId: id, binding } as any
  const stateDir = await realpath(await mkdtemp(join(tmpdir(), 'liwan-backup-by-')))
  try {
    const capture = join(stateDir, 'backups', id, 'store', binding.tenantId, 'candidate', stamp)
    await mkdir(capture, { recursive: true })
    await writeFile(join(capture, 'manifest.json'), JSON.stringify(manifest))
    await writeFile(join(stateDir, 'backups', id, 'reservation.json'), JSON.stringify({ ...reservation, digest: payloadDigest(job) }))
    const issuer = vendorActorIssuer('inst')
    const queries: Array<{ sql: string; params: unknown[] }> = []
    const client = { release() {}, async query(sql: string, params: unknown[] = []) {
      queries.push({ sql, params })
      if (sql.includes('FROM shared_jobs')) return { rowCount: 1, rows: [{ id, control_tenant_id: id, issuer, actor_uid: 7 }] }
      if (sql.includes('FROM vendor_accounts WHERE id')) return { rowCount: 1, rows: [{}] }
      if (sql.includes('FROM vendor_account_roles')) return { rowCount: 1, rows: [{ role: 'operations' }] }
      if (sql.includes('FROM tenants')) return { rowCount: 1, rows: [{ id }] }
      return { rowCount: 1, rows: [{}] }
    } }
    const pool = { connect: async () => client } as any
    await recordOdooBackup(pool, { stateDir } as any, job, { attemptId: id, fence: 1, assertOwned: async () => undefined })
    const insert = queries.find((q) => q.sql.includes('INSERT INTO shared_backups'))!
    expect(insert.params.at(-1)).toBe('account:7')
    // The record keeps the dump digest and the contents-index digest, and the artifact path is the backup directory.
    expect(insert.params.slice(6, 9)).toEqual([manifest.database_sha256, manifest.contents_sha256, join(stateDir, 'backups', id)])
    expect(queries.find((q) => q.sql.includes('INSERT INTO shared_odoo_backups'))!.sql).not.toContain('format')
  } finally { await rm(stateDir, { recursive: true, force: true }) }
})

it('refuses an artifact whose manifest is missing instead of recording it', async () => {
  const { mkdtemp, mkdir, rm, realpath } = await import('node:fs/promises')
  const { tmpdir } = await import('node:os')
  const { join } = await import('node:path')
  const { recordOdooBackup } = await import('./odoo-backup.js')
  const job = { schemaVersion: 1, operation: 'backup', requestId: id, binding } as any
  const stateDir = await realpath(await mkdtemp(join(tmpdir(), 'liwan-backup-nomanifest-')))
  try {
    await mkdir(join(stateDir, 'backups', id), { recursive: true })
    let connected = 0
    const pool = { connect: async () => { connected++; throw Error('the database must not be touched') } } as any
    await expect(recordOdooBackup(pool, { stateDir } as any, job, { attemptId: id, fence: 1, assertOwned: async () => { throw Error('the claim must not be asserted') } })).rejects.toThrow()
    // The manifest is the artifact's only proof of shape: its absence is refused before any row or claim.
    expect(connected).toBe(0)
  } finally { await rm(stateDir, { recursive: true, force: true }) }
})

