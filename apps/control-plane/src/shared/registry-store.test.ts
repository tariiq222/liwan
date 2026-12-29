import { createApp } from '../http.js'
import { signMock as signServiceRequest, mockSessionQuery } from '../__tests__/helpers/vendor-session.js'
import { withPublicationLock, beginPublication } from './registry-publisher.js'
import { expect, it } from 'vitest'
import { registryMutationSchema, publishRegistryMutation, publishTenantMove, recoverRegistry, hostOperatorActor, type RegistryMove } from './registry-store.js'
import { mkdtemp, readFile, writeFile, access, unlink, symlink } from 'node:fs/promises'
import { spawnSync } from 'node:child_process'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import type { Pool } from 'pg'
import { vendorActorIssuer } from '../admin-auth/grants.js'

const installation = 'test-vendor'
const actor = { issuer: vendorActorIssuer(installation), actorUid: 7 }
function fixture() {
  let state = { revision: 0, targets: [] as Record<string, unknown>[], audit: [] as unknown[][] }
  let backup = structuredClone(state)
  let tail = Promise.resolve()
  const flags = { authorized: true, commitUnknown: false, reservedHost: false, failInsert: false, onboarding: false, onboardingStage: 'activating', operationsEnabled: true, operationsCapability: true, hosting: 'shared_managed', maintenance: false, founding: false }
  const queries: string[] = []
  const pool = { connect: async () => {
    let releaseLock: () => void = () => {}
    return {
    release() {},
    async query(sql: string, values: unknown[] = []) {
      queries.push(sql)
      const result = (rows: unknown[] = []) => ({ rowCount: rows.length, rows })
      const session = mockSessionQuery(sql, values)
      if (session) return session
      if (sql === 'SELECT pg_advisory_lock($1)') { const before = tail; tail = new Promise<void>(r => { releaseLock = r }); await before; return result() }
      if (sql === 'SELECT pg_advisory_unlock($1)') { releaseLock(); return result() }
      if (sql === 'BEGIN') { backup = structuredClone(state); return result() }
      if (sql === 'ROLLBACK') { state = structuredClone(backup); return result() }
      if (sql === 'COMMIT') { backup = structuredClone(state); if (flags.commitUnknown) { flags.commitUnknown = false; throw new Error('connection_lost_after_commit') }; return result() }
      if (sql.startsWith('INSERT INTO service_nonces')) return result([{ nonce: values[1] }])
      if (sql.startsWith('DELETE FROM service_nonces')) return result()
      if (sql.includes('FROM billing_source_subscriptions') || sql.includes('FROM billing_source_founding_executions') || sql.includes('FROM entitlement_state') || sql.includes('FROM customers') || sql.includes('FROM shared_jobs')) return result()
      if (sql.includes('SELECT control_tenant_id FROM shared_registry_bindings')) return result()
      if (sql.includes('FROM shared_onboardings')) return result(flags.onboarding ? [{control_tenant_id: input.controlTenantId, issuer: actor.issuer, actor_uid: actor.actorUid, stage: flags.onboardingStage}] : [])
      if (sql.includes('FROM vendor_accounts WHERE id')) return result(flags.authorized ? [{}] : [])
      if (sql.includes('FROM vendor_account_roles')) return result(flags.operationsCapability ? [{ role: 'sales_manager' }, { role: 'operations' }] : [{ role: 'sales_manager' }])
      if (sql.includes('FROM shared_registry_state')) return result([{ revision: state.revision }])
      if (sql.startsWith('SELECT id FROM shared_restore_approvals WHERE control_tenant_id=$1')) return result()
      if (sql.includes('FROM tenant_deletion_requests')) return result()
      if (sql.includes('FROM workspace_maintenance')) return result(flags.maintenance ? [{}] : [])
      if (sql.includes('FROM tenants')) return result(sql.includes('operations_enabled=true') && !flags.operationsEnabled ? [] : [{ id: values[0], hosting_model: flags.hosting }])
      if (sql.includes('FROM shared_registry_hosts')) return result(flags.reservedHost ? [{ control_tenant_id: 'different-owner' }] : [])
      if (sql.includes('FROM shared_registry_bindings')) return result(state.targets)
      if (sql.startsWith('INSERT INTO shared_registry_bindings')) { if (flags.failInsert) throw new Error('insert_failed'); state.targets.push({ tenantId: values[1], host: values[2], database: values[3], filestore: values[4], enabled: values[5], registryRevision: values[6] }); return result() }
      if (sql.startsWith('UPDATE shared_registry_bindings')) { Object.assign(state.targets[0]!, { host: values[0], enabled: values[1], registryRevision: values[2] }); return result() }
      if (sql.startsWith('INSERT INTO shared_registry_hosts')) return result()
      if (sql.startsWith('UPDATE shared_registry_state')) { state.revision = Number(values[0]); return result() }
      if (sql.startsWith('INSERT INTO shared_registry_audit')) { state.audit.push(values); return result() }
      if (sql.startsWith('INSERT INTO audit_events')) { state.audit.push(values); return result() }
      throw new Error('unexpected_sql:' + sql)
    },
  } } } as unknown as Pool
  return { pool, flags, queries, state: () => state }
}
const publicationPath = async () => join(await mkdtemp(join(tmpdir(), 'liwan-registry-store-')), 'registry.json')

const input = { controlTenantId: 'ad03d956-efef-4f80-baf3-9c23ea46e945', expectedSnapshotRevision: 0, target: { host: 'a.invalid', tenantId: 'a', database: 'db_a', filestore: 'db_a', enabled: true, registryRevision: 1, retired: false }, reason: 'Enroll test tenant' }
it('publishes through signed HTTP and real store/filesystem with trusted audit identity', async () => {
  const f=fixture(), path=await publicationPath()
  const key='registry-publication-integration-synthetic-key-'.repeat(2)
  const server=createApp(f.pool,{installationId:installation,key,tenantRegistryPath:path,inventoryPath:'/unused',stateDir:'/unused',repositoryRoot:'/unused',python:'python3'})
  await new Promise<void>(resolve=>server.listen(0,'127.0.0.1',resolve))
  try {
    const address=server.address();if(!address||typeof address==='string')throw Error('missing address')
    const route='/v1/registry/mutations',body=JSON.stringify(input)
    const response=await fetch(`http://127.0.0.1:${address.port}${route}`,{method:'POST',body,headers:{...signServiceRequest({method:'POST',path:route,body,actor:actor.actorUid,issuer:installation,key}),'content-type':'application/json'}})
    expect(response.status).toBe(200);expect(await response.json()).toEqual({snapshotRevision:1})
    expect(JSON.parse(await readFile(path,'utf8'))).toEqual({schemaVersion:1,snapshotRevision:1,targets:[input.target]})
    expect(f.state().audit.flat()).toContain(actor.issuer)
    expect(f.state().audit.flat()).toContain(actor.actorUid)
    // New signed request, same stale CAS: domain conflict, not nonce replay.
    const stale=await fetch(`http://127.0.0.1:${address.port}${route}`,{method:'POST',body,headers:{...signServiceRequest({method:'POST',path:route,body,actor:actor.actorUid,issuer:installation,key}),'content-type':'application/json'}})
    expect(stale.status).toBe(409)
    expect((await stale.json()).code).toBe('registry_revision_conflict')
    expect(f.state().revision).toBe(1)
    expect(f.state().audit).toHaveLength(1)
    expect(JSON.parse(await readFile(path,'utf8'))).toEqual({schemaVersion:1,snapshotRevision:1,targets:[input.target]})
    await expect(access(`${path}.pending`)).rejects.toThrow()
    await expect(access(`${path}.publisher-lock`)).rejects.toThrow()
  } finally {await new Promise<void>(resolve=>server.close(()=>resolve()))}
})
it('recovers committed pending authority through signed HTTP without trusting the old file', async () => {
  const f=fixture(), path=await publicationPath()
  await publishRegistryMutation(f.pool,path,actor,input)
  f.flags.commitUnknown=true
  const disabled={...input,expectedSnapshotRevision:1,target:{...input.target,enabled:false,registryRevision:2}}
  await expect(publishRegistryMutation(f.pool,path,actor,disabled)).rejects.toThrow('connection_lost_after_commit')
  expect(JSON.parse(await readFile(path,'utf8')).targets[0].enabled).toBe(true)
  await access(`${path}.pending`)
  const key='registry-recovery-integration-synthetic-key-'.repeat(2)
  const server=createApp(f.pool,{installationId:installation,key,tenantRegistryPath:path,inventoryPath:'/unused',stateDir:'/unused',repositoryRoot:'/unused',python:'python3'})
  await new Promise<void>(resolve=>server.listen(0,'127.0.0.1',resolve))
  try {
    const address=server.address();if(!address||typeof address==='string')throw Error('missing address')
    const route='/v1/registry/recover',body=JSON.stringify({reason:'Recover synthetic uncertain commit'})
    const response=await fetch(`http://127.0.0.1:${address.port}${route}`,{method:'POST',body,headers:{...signServiceRequest({method:'POST',path:route,body,actor:actor.actorUid,issuer:installation,key}),'content-type':'application/json'}})
    expect(response.status).toBe(200);expect(await response.json()).toEqual({snapshotRevision:2})
    expect(JSON.parse(await readFile(path,'utf8'))).toEqual({schemaVersion:1,snapshotRevision:2,targets:[disabled.target]})
    expect(f.state().audit.at(-1)).toContain('registry.recovery_requested')
    await expect(access(`${path}.pending`)).rejects.toThrow()
    await expect(access(`${path}.publisher-lock`)).rejects.toThrow()
  } finally {await new Promise<void>(resolve=>server.close(()=>resolve()))}
})
it('refuses exhausted snapshot revision before creating a publication barrier', async () => {
  const f=fixture(),path=await publicationPath()
  f.state().revision=Number.MAX_SAFE_INTEGER-1
  await expect(publishRegistryMutation(f.pool,path,actor,{...input,expectedSnapshotRevision:Number.MAX_SAFE_INTEGER-1})).rejects.toThrow('registry_revision_exhausted')
  await expect(access(`${path}.pending`)).rejects.toThrow()
  expect(f.state().targets).toEqual([])
})
it('excludes both SQL mutation and recovery while another publisher retains filesystem ownership', async () => {
  const f = fixture(), path = await publicationPath()
  await withPublicationLock(path, async () => {
    await expect(publishRegistryMutation(f.pool,path,actor,input)).rejects.toThrow('registry_lock_unavailable')
    await expect(recoverRegistry(f.pool,path,actor,'Competing recovery')).rejects.toThrow('registry_lock_unavailable')
    expect(f.queries).toEqual([])
  })
  expect((await publishRegistryMutation(f.pool,path,actor,input)).snapshotRevision).toBe(1)
})
it('recovers a rolled-back first publication to an empty deny-all authority', async () => {
  const f = fixture(), path = await publicationPath()
  f.flags.failInsert = true
  await expect(publishRegistryMutation(f.pool, path, actor, input)).rejects.toThrow('insert_failed')
  await access(`${path}.pending`)
  const recovered = await recoverRegistry(f.pool, path, actor, 'Recover failed bootstrap')
  expect(recovered.targets).toEqual([])
  expect(recovered.snapshotRevision).toBe(0)
  await expect(access(`${path}.pending`)).rejects.toThrow()
  f.flags.failInsert = false
  expect((await publishRegistryMutation(f.pool, path, actor, input)).targets).toHaveLength(1)
})
it('never audits a failed missing-marker recovery as completed', async () => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  await expect(recoverRegistry(f.pool, path, actor, 'No pending recovery')).rejects.toMatchObject({ code: 'registry_recovery_not_needed' })
  expect(f.state().audit.at(-1)?.[1]).toBe('registry.recovery_requested')
  expect(f.state().audit.flat()).not.toContain('registry.recovered')
})
const denyAll = JSON.stringify({ schemaVersion: 1, snapshotRevision: 0, targets: [] })
const published = { schemaVersion: 1, snapshotRevision: 1, targets: [input.target] }
it('republishes the database snapshot over the deny-all file of a rebuilt host and clears its own barrier', async () => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  await writeFile(path, denyAll)
  const recovered = await recoverRegistry(f.pool, path, actor, 'Rebuilt host, empty registry')
  expect(recovered).toEqual(published)
  expect(JSON.parse(await readFile(path, 'utf8'))).toEqual(published)
  expect(f.state().audit.at(-1)?.[1]).toBe('registry.recovery_requested')
  await expect(access(`${path}.pending`)).rejects.toThrow()
  await expect(access(`${path}.publisher-lock`)).rejects.toThrow()
})
it('republishes the database snapshot when the registry file is missing', async () => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  await unlink(path)
  expect(await recoverRegistry(f.pool, path, actor, 'Registry file lost')).toEqual(published)
  expect(JSON.parse(await readFile(path, 'utf8'))).toEqual(published)
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it('resumes a recovery that crashed after starting its barrier', async () => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  await writeFile(path, denyAll)
  await beginPublication(path, 1)
  expect(await recoverRegistry(f.pool, path, actor, 'Resume interrupted republication')).toEqual(published)
  expect(JSON.parse(await readFile(path, 'utf8'))).toEqual(published)
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it.each([
  ['a file at the database revision', JSON.stringify(published), 'registry_recovery_not_needed'],
  ['a file ahead of the database', JSON.stringify({ ...published, snapshotRevision: 5 }), 'registry_ahead_of_database'],
  ['a file that is not a snapshot', '{not json', 'registry_file_unreadable'],
  ['a file without a revision', JSON.stringify({ targets: [] }), 'registry_file_unreadable'],
])('refuses to republish over %s and leaves it untouched', async (_name, bytes, code) => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  await writeFile(path, bytes)
  await expect(recoverRegistry(f.pool, path, actor, 'Registry already carries authority')).rejects.toMatchObject({ code })
  expect(await readFile(path, 'utf8')).toBe(bytes)
  await expect(access(`${path}.pending`)).rejects.toThrow()
  await expect(access(`${path}.publisher-lock`)).rejects.toThrow()
})
it.each([
  ['a bare revision', { snapshotRevision: 0 }],
  ['a wrong schema version with malformed targets', { schemaVersion: 2, snapshotRevision: 1, targets: 'x' }],
  ['revision zero carrying a target', { schemaVersion: 1, snapshotRevision: 0, targets: [input.target] }],
  ['an extra field', { ...published, snapshotRevision: 2, extra: true }],
  ['a malformed target', { schemaVersion: 1, snapshotRevision: 2, targets: [{ ...input.target, database: 'x', filestore: 'y' }] }],
])('does not overwrite %s although the database is ahead', async (_name, content) => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  f.state().revision = 3
  const bytes = JSON.stringify(content)
  await writeFile(path, bytes)
  await expect(recoverRegistry(f.pool, path, actor, 'File is not a snapshot')).rejects.toMatchObject({ code: 'registry_file_unreadable' })
  expect(await readFile(path, 'utf8')).toBe(bytes)
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it('refuses a registry path that is a symlink, a dangling symlink or a FIFO without reading it', async () => {
  const f = fixture()
  await publishRegistryMutation(f.pool, await publicationPath(), actor, input)
  f.state().revision = 3
  const links = async (make: (path: string, other: string) => void | Promise<void>) => {
    const path = await publicationPath()
    await make(path, join(path, '..', 'other.json'))
    await expect(recoverRegistry(f.pool, path, actor, 'Registry path is not a regular file')).rejects.toMatchObject({ code: 'registry_file_unreadable' })
    await expect(access(`${path}.pending`)).rejects.toThrow()
    await expect(access(`${path}.publisher-lock`)).rejects.toThrow()
    return path
  }
  const target = JSON.stringify(published)
  const linked = await links(async (path, other) => { await writeFile(other, target); await symlink(other, path) })
  expect(await readFile(join(linked, '..', 'other.json'), 'utf8')).toBe(target)
  await links((path, other) => symlink(other, path))
  await links(path => { expect(spawnSync('mkfifo', [path]).status).toBe(0) })
})
it('has nothing to republish while the database is at revision zero', async () => {
  const f = fixture(), path = await publicationPath()
  await expect(recoverRegistry(f.pool, path, actor, 'Empty database, missing file')).rejects.toMatchObject({ code: 'registry_recovery_not_needed' })
  await expect(access(path)).rejects.toThrow()
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it('publishes authorized mutations with matching audit and refuses a stale writer', async () => {
  const f = fixture(), path = await publicationPath()
  const published = await publishRegistryMutation(f.pool, path, actor, input)
  expect(published.snapshotRevision).toBe(1)
  expect(JSON.parse(await readFile(path, 'utf8'))).toEqual(published)
  expect(f.state().audit).toHaveLength(1)
  await expect(publishRegistryMutation(f.pool, path, actor, input)).rejects.toThrow('registry_revision_conflict')
  expect(f.state().revision).toBe(1)
})
it('never clears the barrier on uncertain commit and recovers disabled authority', async () => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  f.flags.commitUnknown = true
  await expect(publishRegistryMutation(f.pool, path, actor, { ...input, expectedSnapshotRevision: 1, target: { ...input.target, enabled: false, registryRevision: 2 } })).rejects.toThrow('connection_lost_after_commit')
  await access(`${path}.pending`)
  // The barrier names the revision the publication was committing, so offline recovery can tell this
  // stale (still enabled) file from a published one.
  expect(JSON.parse(await readFile(`${path}.pending`, 'utf8'))).toEqual({ snapshotRevision: 2 })
  expect(JSON.parse(await readFile(path, 'utf8')).targets[0].enabled).toBe(true)
  const recovered = await recoverRegistry(f.pool, path, actor, 'Recover after disconnect')
  expect(recovered.targets[0]!.enabled).toBe(false)
  expect(JSON.parse(await readFile(path, 'utf8')).targets[0].enabled).toBe(false)
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it('recovers after a hard crash: the offline tool frees only the stale lock, then the control plane republishes', async () => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  f.flags.commitUnknown = true
  await expect(publishRegistryMutation(f.pool, path, actor, { ...input, expectedSnapshotRevision: 1, target: { ...input.target, enabled: false, registryRevision: 2 } })).rejects.toThrow('connection_lost_after_commit')
  // A SIGKILLed publisher cannot run its finally block: its lock stays too (see registry-publisher.test.ts).
  await writeFile(`${path}.publisher-lock`, JSON.stringify({ owner: 'crashed', pid: 2147483646 }))
  const staleFile = await readFile(path), barrier = await readFile(`${path}.pending`)
  const tool = new URL('../../../../deploy/shared/registry-recover.mjs', import.meta.url).pathname
  const run = (...args: string[]) => spawnSync(process.execPath, [tool, '--registry', path, ...args], { encoding: 'utf8' })

  // Without the lock step the documented control-plane route is a dead end.
  await expect(recoverRegistry(f.pool, path, actor, 'Recover after hard crash')).rejects.toThrow('registry_lock_unavailable')
  // The tool refuses to clear the barrier for the older file, and the lock-only mode leaves it alone.
  expect(run('--confirm').status).toBe(1)
  expect(run('--release-lock', '--confirm').status).toBe(0)
  await expect(access(`${path}.publisher-lock`)).rejects.toThrow()
  expect(await readFile(`${path}.pending`)).toEqual(barrier)
  expect(await readFile(path)).toEqual(staleFile)
  expect(run('--confirm').status).toBe(1)
  await access(`${path}.pending`)

  const recovered = await recoverRegistry(f.pool, path, actor, 'Recover after hard crash')
  expect(recovered.targets[0]!.enabled).toBe(false)
  expect(JSON.parse(await readFile(path, 'utf8'))).toEqual({ schemaVersion: 1, snapshotRevision: 2, targets: [{ ...input.target, enabled: false, registryRevision: 2 }] })
  await expect(access(`${path}.pending`)).rejects.toThrow()
  await expect(access(`${path}.publisher-lock`)).rejects.toThrow()
})
it('denies a revoked manager before writing a publication barrier', async () => {
  const f = fixture(), path = await publicationPath()
  f.flags.authorized = false
  await expect(publishRegistryMutation(f.pool, path, actor, input)).rejects.toThrow('registry_forbidden')
  await expect(access(`${path}.pending`)).rejects.toThrow()
  expect(f.state().audit).toHaveLength(0)
})
it('rejects reallocation of an existing identity and reuse of a reserved host', async () => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  await expect(publishRegistryMutation(f.pool, path, actor, { ...input, expectedSnapshotRevision: 1, target: { ...input.target, database: 'other', filestore: 'other', registryRevision: 2 } })).rejects.toThrow('tenant_binding_immutable')
  f.flags.reservedHost = true
  await expect(publishRegistryMutation(f.pool, path, actor, { ...input, expectedSnapshotRevision: 1, target: { ...input.target, host: 'reserved.invalid', registryRevision: 2 } })).rejects.toThrow('registry_host_reserved')
  expect(f.state().revision).toBe(1)
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it('serializes competing mutations and accepts only one expected revision', async () => {
  const f = fixture(), path = await publicationPath()
  const results = await Promise.allSettled([publishRegistryMutation(f.pool, path, actor, input), publishRegistryMutation(f.pool, path, actor, input)])
  expect(results.map(r => r.status).sort()).toEqual(['fulfilled', 'rejected'])
  expect(f.state().audit).toHaveLength(1)
})
it('accepts explicit UUID mapping, canonical host and two revision controls', () => {
  expect(registryMutationSchema.parse(input)).toEqual(input)
})
it('rejects caller authority and mismatched filestore', () => {
  expect(() => registryMutationSchema.parse({ ...input, actorUid: 7 })).toThrow()
  expect(() => registryMutationSchema.parse({ ...input, target: { ...input.target, filestore: 'other' } })).toThrow()
})
it('rejects noncanonical hosts and unbounded revision', () => {
  expect(() => registryMutationSchema.parse({ ...input, target: { ...input.target, host: 'A.invalid' } })).toThrow()
  expect(() => registryMutationSchema.parse({ ...input, expectedSnapshotRevision: Number.MAX_SAFE_INTEGER + 1 })).toThrow()
})

it.each(['operationsEnabled','operationsCapability'] as const)('rechecks %s inside first-route publication before opening the barrier', async revoked => {
  const f=fixture(), path=await publicationPath()
  f.flags.onboarding=true
  f.flags[revoked]=false
  await expect(publishRegistryMutation(f.pool,path,actor,input)).rejects.toMatchObject({code:revoked==='operationsEnabled'?'tenant_operations_unavailable':'shared_onboarding_forbidden'})
  expect(f.state().targets).toEqual([])
  expect(f.queries.some(sql=>sql.startsWith('INSERT INTO shared_registry_bindings'))).toBe(false)
  expect(f.queries.some(sql=>sql.includes('FROM vendor_accounts WHERE id') && sql.endsWith('FOR SHARE'))).toBe(true)
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it.each(['operationsEnabled','operationsCapability'] as const)('recovery preserves fail-closed barrier when %s is revoked after commit', async revoked => {
  const f=fixture(), path=await publicationPath()
  f.flags.onboarding=true
  f.flags.commitUnknown=true
  await expect(publishRegistryMutation(f.pool,path,actor,input)).rejects.toThrow('connection_lost_after_commit')
  await access(`${path}.pending`)
  f.flags[revoked]=false
  await expect(recoverRegistry(f.pool,path,actor,'Recover interrupted activation')).rejects.toMatchObject({code:revoked==='operationsEnabled'?'tenant_operations_unavailable':'shared_onboarding_forbidden'})
  await access(`${path}.pending`)
})

it('cannot recover an enabled pending snapshot after readiness was quarantined', async()=>{
  const f=fixture(),path=await publicationPath()
  f.flags.onboarding=true;f.flags.commitUnknown=true
  await expect(publishRegistryMutation(f.pool,path,actor,input)).rejects.toThrow('connection_lost_after_commit')
  f.flags.onboardingStage='needs_intervention'
  await expect(recoverRegistry(f.pool,path,actor,'Readiness was lost')).rejects.toMatchObject({code:'shared_onboarding_readiness_required'})
  await access(`${path}.pending`)
})

// The host operator skips only its own capability check: the onboarding owner's grants, the stage and the tenant still decide.
async function rebuiltHostWithActivatingOnboarding() {
  const f=fixture(),path=await publicationPath()
  f.flags.onboarding=true
  await publishRegistryMutation(f.pool,path,actor,input)
  await writeFile(path,denyAll)
  return {f,path}
}
it('lets the host operator recover over an activating onboarding whose owner holds both capabilities', async()=>{
  const {f,path}=await rebuiltHostWithActivatingOnboarding()
  expect(await recoverRegistry(f.pool,path,hostOperatorActor(),'Rebuilt host, activating onboarding')).toEqual(published)
  expect(JSON.parse(await readFile(path,'utf8'))).toEqual(published)
  expect(f.state().audit.at(-1)?.slice(0,2)).toEqual(['operator','registry.recovery_requested'])
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it.each(['operationsEnabled','operationsCapability'] as const)('refuses the host operator when %s of the onboarding owner is revoked', async revoked => {
  const {f,path}=await rebuiltHostWithActivatingOnboarding()
  f.flags[revoked]=false
  await expect(recoverRegistry(f.pool,path,hostOperatorActor(),'Rebuilt host, revoked owner')).rejects.toMatchObject({code:revoked==='operationsEnabled'?'tenant_operations_unavailable':'shared_onboarding_forbidden'})
  expect(await readFile(path,'utf8')).toBe(denyAll)
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it.each(['reserved','queued','verifying','needs_intervention'])('refuses the host operator while the onboarding is %s', async stage => {
  const {f,path}=await rebuiltHostWithActivatingOnboarding()
  f.flags.onboardingStage=stage
  await expect(recoverRegistry(f.pool,path,hostOperatorActor(),'Rebuilt host, onboarding not ready')).rejects.toMatchObject({code:'shared_onboarding_readiness_required'})
  expect(await readFile(path,'utf8')).toBe(denyAll)
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it('never lets the host operator publish an ordinary registry mutation', async()=>{
  const f=fixture(),path=await publicationPath()
  await expect(publishRegistryMutation(f.pool,path,hostOperatorActor(),input)).rejects.toMatchObject({code:'registry_forbidden',status:403})
  expect(f.state().targets).toEqual([])
  expect(f.state().revision).toBe(0)
  await expect(access(path)).rejects.toThrow()
  await expect(access(`${path}.pending`)).rejects.toThrow()
})

it.each(['dedicated_managed', 'customer_hosted'])('refuses a mutation of a %s tenant before the barrier: its old copy never comes back beside the live one', async hosting => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  f.flags.hosting = hosting
  const before = structuredClone(f.state())
  await expect(publishRegistryMutation(f.pool, path, actor, { ...input, expectedSnapshotRevision: 1, target: { ...input.target, registryRevision: 2 } })).rejects.toMatchObject({ code: 'tenant_hosted_elsewhere', status: 409 })
  expect(f.state()).toEqual(before)
  await expect(access(`${path}.pending`)).rejects.toThrow()
})

it.each([true, false])('refuses a mutation (enabled: %s) of a workspace closed for maintenance before the barrier: only its own command publishes it', async enabled => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  f.flags.maintenance = true
  const before = structuredClone(f.state())
  await expect(publishRegistryMutation(f.pool, path, actor, { ...input, expectedSnapshotRevision: 1, target: { ...input.target, enabled, registryRevision: 2 } })).rejects.toMatchObject({ code: 'workspace_maintenance_open', status: 409 })
  expect(f.state()).toEqual(before)
  await expect(access(`${path}.pending`)).rejects.toThrow()
})

const move = { controlTenantId: input.controlTenantId, target: input.target }
const request = { reason: 'Move test tenant', dryRun: false }
it('publishes a tenant move for the host operator only, audited as the operator', async () => {
  const f = fixture(), path = await publicationPath()
  for (const other of [actor, { issuer: 'operator', actorUid: 0 }]) await expect(publishTenantMove(f.pool, path, other, request, async () => ({ result: 'moved', change: move }))).rejects.toMatchObject({ code: 'registry_forbidden', status: 403 })
  expect(f.queries).toEqual([])
  expect(await publishTenantMove(f.pool, path, hostOperatorActor(), request, async () => ({ result: 'moved', change: move }))).toBe('moved')
  expect(JSON.parse(await readFile(path, 'utf8'))).toEqual(published)
  expect(f.state().audit).toEqual([[1, move.controlTenantId, 0, 'operator', request.reason, null, move.target]])
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it.each<[string, string, object, () => Promise<RegistryMove<string>>]>([
  ['a refused move', 'refused', {}, async () => { throw new Error('refused') }],
  ['a failed registry write', 'insert_failed', { failInsert: true }, async () => ({ result: 'moved', change: move })],
])('leaves no change, file or barrier after %s', async (_name, message, flags, run) => {
  const f = fixture(), path = await publicationPath()
  Object.assign(f.flags, flags)
  await expect(publishTenantMove(f.pool, path, hostOperatorActor(), request, run)).rejects.toThrow(message)
  expect(f.state()).toEqual({ revision: 0, targets: [], audit: [] })
  await expect(access(path)).rejects.toThrow()
  await expect(access(`${path}.pending`)).rejects.toThrow()
  await expect(access(`${path}.publisher-lock`)).rejects.toThrow()
})
it('writes and rolls back on a dry run', async () => {
  const f = fixture(), path = await publicationPath()
  expect(await publishTenantMove(f.pool, path, hostOperatorActor(), { ...request, dryRun: true }, async () => ({ result: 'moved', change: move }))).toBe('moved')
  expect(f.queries.some(sql => sql.startsWith('INSERT INTO shared_registry_audit'))).toBe(true)
  expect(f.state()).toEqual({ revision: 0, targets: [], audit: [] })
  await expect(access(path)).rejects.toThrow()
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it('refuses any move over an unfinished publication, and a move with nothing to do while the file is behind', async () => {
  const f = fixture(), path = await publicationPath()
  await publishRegistryMutation(f.pool, path, actor, input)
  const nothing = () => publishTenantMove(f.pool, path, hostOperatorActor(), request, async () => ({ result: 'unchanged', change: null }))
  expect(await nothing()).toBe('unchanged')
  await writeFile(path, denyAll)
  await expect(nothing()).rejects.toMatchObject({ code: 'registry_publication_incomplete' })
  await beginPublication(path, 1)
  await expect(nothing()).rejects.toMatchObject({ code: 'registry_publication_incomplete' })
  await recoverRegistry(f.pool, path, actor, 'Finish the publication')
  expect(await nothing()).toBe('unchanged')
})

it('does not enable a founding route when the source delivery confirmation refuses', async () => {
  const f = fixture(), path = await publicationPath()
  const permit = { state: 'publishing', binding: { control_tenant_id: input.controlTenantId, host: 'a.invalid', database: 'db_a', filestore: 'db_a' }, grant: {} } as any
  await expect(publishRegistryMutation(f.pool, path, actor, input, { founding: { permit, confirm: async () => { throw Error('founding_execution_expired') }, onPublished: async () => {} } })).rejects.toThrow()
  expect(f.state().targets).toEqual([])
  await expect(access(path)).rejects.toThrow()
})
