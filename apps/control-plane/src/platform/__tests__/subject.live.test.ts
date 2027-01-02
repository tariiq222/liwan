import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { migrate, transaction, requireServingDatabase } from '../../db.js'
import { grantPlatformActor, revokePlatformActor, actorHasCapability, platformJobActor, revokeAllPlatformActors } from '../actors.js'
import { requireCaptureGrant, requireJobRequestAuthority } from '../../shared/job-store.js'
import { call, config, issuer, signed } from './helpers.js'
import { vendorAccount } from '../../__tests__/helpers/vendor-session.js'
import { sharedTenantWithBinding, stuckBackupJob } from '../../__tests__/helpers/stuck-shared-job.js'
import { requestSharedJobRecovery, processJobRecoveries } from '../../shared/job-recovery.js'
import { requestSharedJobAbandon, processJobAbandonments } from '../../shared/job-abandon.js'
import { actorRevokeAll } from '../../admin-cli/actor-revoke-all.js'
import { actorGrant } from '../../admin-cli/actor-grant.js'
import type { Config } from '../../config.js'
import { requestWorkspaceBackup } from '../../shared/workspace-backup.js'
import { createCaptureSlot, runSharedJob } from '../../shared/job-worker.js'
import { businessKey, payloadDigest } from '../../shared/provisioning.js'
import { recordPlatformCall } from '../audit.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
if (url) {
  const parsed = new URL(url)
  if (parsed.hostname !== '127.0.0.1' || !/^liwan_control_scratch_[a-z0-9]+$/.test(parsed.pathname.slice(1))) throw new Error('private loopback scratch database required')
}
describe.skipIf(!url)('platform subject authority (PostgreSQL)', () => { // An explicit private scratch URL keeps default unit runs away from databases.
  const owner = new Pool({ connectionString: url })
  const pool = new Pool({ connectionString: process.env.CONTROL_SUBJECT_RUNTIME_DATABASE_URL ?? url })
  const change = { by: 'fixture:owner', reason: 'Verified permanent account identity' }
  beforeAll(async () => { await migrate(owner); if (process.env.CONTROL_SUBJECT_RUNTIME_DATABASE_URL) await requireServingDatabase(pool) })
  afterAll(async () => { await pool.end(); await owner.end() })
  const identity = () => ({ issuer, subject: randomUUID(), user_id: 7_000_000 + Math.floor(Math.random() * 1_000_000) })

  it('grants only an exact issuer and subject, checking the assigned numeric display metadata', async () => {
    const actor = identity()
    const granted = await grantPlatformActor(pool, { ...actor, capability: 'audit.read', ...change })
    expect(granted).toMatchObject({ ...actor, grant_id: expect.any(String) })
    expect(await actorHasCapability(pool, actor, 'audit.read')).toBe(true)
    for (const other of [{ ...actor, issuer: 'replacement-instance' }, { ...actor, subject: randomUUID() }, { ...actor, user_id: actor.user_id + 1 }]) {
      expect(await actorHasCapability(pool, other, 'audit.read')).toBe(false)
    }
    expect((await grantPlatformActor(pool, { ...actor, capability: 'audit.read', ...change })).grant_id).toBe(granted.grant_id)
    await expect(grantPlatformActor(pool, { ...actor, user_id: actor.user_id + 1, capability: 'operations.manage', ...change })).rejects.toThrow('platform_actor_account_mismatch')
    await expect(actorGrant({ pool, config: { platform: config } as Config, out: () => {} }, [String(actor.user_id + 1), '--issuer', issuer, '--subject', actor.subject, '--capability', 'operations.manage', '--operator', 'owner', '--reason', 'Verify the assigned account', '--dry-run'])).rejects.toThrow('platform_actor_account_mismatch')
  })

  it('requires subject identity in signed calls and records original issuer, subject and grant', async () => {
    const actor = identity()
    const granted = await grantPlatformActor(pool, { ...actor, capability: 'audit.read', ...change })
    const path = '/v1/platform/audit/platform-calls'
    expect((await call(pool, signed({ path, actor: actor.user_id, subject: actor.subject })))?.status).toBe(200)
    expect((await call(pool, signed({ path, actor: actor.user_id, subject: randomUUID() })))?.status).toBe(403)
    const audit = (await pool.query('SELECT issuer,actor_subject,grant_id,result FROM platform_audit_events WHERE actor_user_id=$1 ORDER BY created_at', [actor.user_id])).rows
    expect(audit).toEqual([
      { issuer, actor_subject: actor.subject, grant_id: granted.grant_id, result: 'authorized' },
      { issuer, actor_subject: actor.subject, grant_id: granted.grant_id, result: 'succeeded' },
      { issuer, actor_subject: expect.any(String), grant_id: null, result: 'refused' },
    ])
  })

  it('refuses an audit grant reference paired with another issuer, subject or numeric account', async () => {
    const actor = identity()
    const grant = await grantPlatformActor(pool, { ...actor, capability: 'audit.read', ...change })
    const call = { issuer: actor.issuer, actor_subject: actor.subject, actor_user_id: actor.user_id, grant_id: grant.grant_id, capability: 'audit.read' as const, method: 'POST', route: 'audit.list', target: null, result: 'authorized' as const, status: null, code: null }
    for (const mismatch of [{ issuer: 'another-instance' }, { actor_subject: randomUUID() }, { actor_user_id: actor.user_id + 1 }]) {
      await expect(recordPlatformCall(pool, { ...call, ...mismatch })).rejects.toMatchObject({ code: '23503', constraint: 'platform_audit_grant_identity' })
    }
    await expect(recordPlatformCall(pool, call)).resolves.toBeUndefined()
  })

  it.each(['operations.manage', 'backups.start'] as const)('never lets a regrant revive queued %s authority', async capability => {
    const actor = identity()
    const original = await grantPlatformActor(pool, { ...actor, capability, ...change })
    const oldJobActor = platformJobActor(original)
    await revokePlatformActor(pool, { ...actor, capability, ...change })
    const replacement = await grantPlatformActor(pool, { ...actor, capability, ...change })
    expect(replacement.grant_id).not.toBe(original.grant_id)
    expect(oldJobActor.issuer).toBe(`platform:${original.grant_id}`)
    if (capability === 'backups.start') {
      await expect(transaction(pool, client => requireCaptureGrant(client, oldJobActor))).rejects.toThrow('shared_job_forbidden')
      await expect(transaction(pool, client => requireCaptureGrant(client, platformJobActor(replacement)))).resolves.toBeUndefined()
      await expect(transaction(pool, client => requireCaptureGrant(client, { issuer: 'platform', actorUid: actor.user_id }))).rejects.toThrow('shared_job_forbidden')
    } else {
      const tenant = randomUUID()
      await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'subject fixture','saas','shared_managed',$2,true)", [tenant, `subject-${tenant}`])
      await expect(transaction(pool, client => requireJobRequestAuthority(client, tenant, oldJobActor))).rejects.toThrow('shared_job_forbidden')
      await expect(transaction(pool, client => requireJobRequestAuthority(client, tenant, platformJobActor(replacement)))).resolves.toBeUndefined()
    }
  })

  it.each(['recovery', 'abandonment'] as const)('refuses another grant replaying a pending %s and never observes the old request', async kind => {
    const vendorAccountId = await vendorAccount(owner, ['sales_manager', 'operations'])
    const vendor = { issuer: 'subject-fixture:vendor-account', actorUid: vendorAccountId }
    const tenant = await sharedTenantWithBinding(pool, vendor, 'subject')
    const job = await stuckBackupJob(pool, tenant, vendor)
    const requestId = (await pool.query("SELECT payload->>'requestId' AS request_id FROM shared_jobs WHERE id=$1", [job])).rows[0].request_id
    const actor = identity()
    const first = await grantPlatformActor(pool, { ...actor, capability: 'operations.manage', ...change })
    const ask = kind === 'recovery' ? requestSharedJobRecovery : requestSharedJobAbandon
    const work = kind === 'recovery' ? processJobRecoveries : processJobAbandonments
    await ask(pool, tenant, job, platformJobActor(first), 'Synthetic pending request')
    await revokePlatformActor(pool, { ...actor, capability: 'operations.manage', ...change })
    const next = await grantPlatformActor(pool, { ...actor, capability: 'operations.manage', ...change })
    await expect(ask(pool, tenant, job, platformJobActor(next), 'Fresh explicit request')).rejects.toThrow('shared_job_forbidden')
    let observed = 0
    await work(pool, { observe: async job => { if (job.requestId === requestId) observed++; return { state: 'absent' } }, applyFenced: async () => { throw new Error('never apply') } })
    expect(observed).toBe(0)
    const table = kind === 'recovery' ? 'shared_job_recoveries' : 'shared_job_abandonments'
    expect((await pool.query(`SELECT state,error FROM ${table} WHERE job_id=$1`, [job])).rows).toEqual([{ state: 'failed', error: 'shared_job_forbidden' }])
    expect((await pool.query('SELECT state FROM shared_jobs WHERE id=$1', [job])).rows).toEqual([{ state: 'needs_intervention' }])
  })

  it('requires confirmation, keeps dry-run read-only, and atomically revokes every issuer and subject with an audited count', async () => {
    const first = identity(), second = { ...identity(), issuer: 'another-trusted-instance' }
    await grantPlatformActor(pool, { ...first, capability: 'audit.read', ...change })
    await grantPlatformActor(pool, { ...second, capability: 'operations.manage', ...change })
    const active = async () => Number((await pool.query('SELECT count(*) AS n FROM platform_actors WHERE revoked_at IS NULL')).rows[0].n)
    const before = await active(), out: string[] = []
    const context = { pool, config: { platform: config } as Config, out: (line: string) => { out.push(line) } }
    const flags = ['--operator', 'owner', '--reason', 'Replacing the Liwan instance']
    await expect(actorRevokeAll(context, flags)).rejects.toThrow('--confirm')
    expect(await active()).toBe(before)
    await actorRevokeAll(context, [...flags, '--confirm', 'revoke-all-platform-grants', '--dry-run'])
    expect(await active()).toBe(before)
    expect(out).toEqual([`dry run: would revoke ${before} platform grant(s)`])
    await actorRevokeAll(context, [...flags, '--confirm', 'revoke-all-platform-grants'])
    expect(await active()).toBe(0)
    expect((await pool.query("SELECT actor,metadata FROM audit_events WHERE action='platform_actor.all_revoked' ORDER BY created_at DESC LIMIT 1")).rows).toEqual([{ actor: 'cli:owner', metadata: { count: before } }])
    expect(await actorHasCapability(pool, first, 'audit.read')).toBe(false)
    expect(await actorHasCapability(pool, second, 'operations.manage')).toBe(false)
  })

  it.each(['recovery', 'abandonment'] as const)('does not let a late %s outcome overwrite a newer request', async kind => {
    const vendorAccountId = await vendorAccount(owner, ['sales_manager', 'operations'])
    const vendor = { issuer: 'subject-fixture:vendor-account', actorUid: vendorAccountId }
    const tenant = await sharedTenantWithBinding(pool, vendor, 'late')
    const jobId = await stuckBackupJob(pool, tenant, vendor)
    const requestId = (await pool.query("SELECT payload->>'requestId' AS request_id FROM shared_jobs WHERE id=$1", [jobId])).rows[0].request_id
    const actor = identity()
    const original = await grantPlatformActor(pool, { ...actor, capability: 'operations.manage', ...change })
    const ask = kind === 'recovery' ? requestSharedJobRecovery : requestSharedJobAbandon
    const work = kind === 'recovery' ? processJobRecoveries : processJobAbandonments
    const table = kind === 'recovery' ? 'shared_job_recoveries' : 'shared_job_abandonments'
    await ask(pool, tenant, jobId, platformJobActor(original), 'Original request')
    let newIssuer = ''
    await work(pool, { applyFenced: async () => { throw new Error('never apply') }, observe: async job => {
      if (job.requestId !== requestId) return { state: 'unknown' }
      await revokePlatformActor(pool, { ...actor, capability: 'operations.manage', ...change })
      const next = await grantPlatformActor(pool, { ...actor, capability: 'operations.manage', ...change })
      await work(pool, { applyFenced: async () => { throw new Error('never apply') }, observe: async () => { throw new Error('revoked request must not observe') } })
      newIssuer = platformJobActor(next).issuer
      await ask(pool, tenant, jobId, platformJobActor(next), 'Fresh replacement request')
      return kind === 'recovery' ? { state: 'present', binding: job.binding, businessKey: businessKey(job), payloadDigest: payloadDigest(job), verified: true } : { state: 'absent' }
    } })
    expect((await pool.query(`SELECT issuer,state,error FROM ${table} WHERE job_id=$1`, [jobId])).rows).toEqual([{ issuer: newIssuer, state: 'pending', error: null }])
    expect((await pool.query('SELECT state FROM shared_jobs WHERE id=$1', [jobId])).rows).toEqual([{ state: 'needs_intervention' }])
    // Close this fixture before the next table-wide worker pass without observing any external system.
    await work(pool, { applyFenced: async () => { throw new Error('never apply') }, observe: async job => kind === 'recovery' ? { state: 'present', binding: job.binding, businessKey: businessKey(job), payloadDigest: payloadDigest(job), verified: true } : { state: 'absent' } })
  })

  it('never starts an old queued capture after the account is granted again', async () => {
    const vendorAccountId = await vendorAccount(owner, ['sales_manager', 'operations'])
    const tenant = await sharedTenantWithBinding(pool, { issuer: 'subject-fixture:vendor-account', actorUid: vendorAccountId }, 'capture')
    const actor = identity()
    const grant = await grantPlatformActor(pool, { ...actor, capability: 'backups.start', ...change })
    const tenancy = process.env.LIWAN_TENANCY_MODE, socket = process.env.LIWAN_BACKUP_SOCKET
    process.env.LIWAN_TENANCY_MODE = 'shared'
    process.env.LIWAN_BACKUP_SOCKET = '/synthetic-never-opened-backup.sock'
    try {
      const queued = await requestWorkspaceBackup(pool, { tenant_id: tenant, request_id: randomUUID(), actor: { ...actor, grant_id: grant.grant_id, capability: 'backups.start' }, reason: 'Synthetic capture request' })
      await revokePlatformActor(pool, { ...actor, capability: 'backups.start', ...change })
      await grantPlatformActor(pool, { ...actor, capability: 'backups.start', ...change })
      let captures = 0
      const slot = createCaptureSlot()
      await runSharedJob(pool, queued.id, { observe: async () => { throw new Error('never observe') }, applyFenced: async () => { throw new Error('never apply') }, capture: async () => { captures++; return { capturedAt: new Date().toISOString() } } }, slot)
      await slot.settled()
      expect(captures).toBe(0)
      expect((await pool.query("SELECT state,journal->>'error_code' AS error FROM shared_jobs WHERE id=$1", [queued.id])).rows).toEqual([{ state: 'failed', error: 'shared_job_forbidden' }])
    } finally {
      if (tenancy === undefined) delete process.env.LIWAN_TENANCY_MODE; else process.env.LIWAN_TENANCY_MODE = tenancy
      if (socket === undefined) delete process.env.LIWAN_BACKUP_SOCKET; else process.env.LIWAN_BACKUP_SOCKET = socket
    }
  })

  it('rolls back every revocation if its replacement audit receipt cannot be recorded', async () => {
    const actor = identity()
    await grantPlatformActor(pool, { ...actor, capability: 'audit.read', ...change })
    await owner.query("CREATE FUNCTION subject_fixture_refuse_receipt() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.action='platform_actor.all_revoked' THEN RAISE EXCEPTION 'fixture_receipt_unavailable'; END IF; RETURN NEW; END $$; CREATE TRIGGER subject_fixture_refuse_receipt BEFORE INSERT ON audit_events FOR EACH ROW EXECUTE FUNCTION subject_fixture_refuse_receipt()")
    try {
      await expect(revokeAllPlatformActors(pool, change)).rejects.toThrow('fixture_receipt_unavailable')
      expect(await actorHasCapability(pool, actor, 'audit.read')).toBe(true)
    } finally {
      await owner.query('DROP TRIGGER subject_fixture_refuse_receipt ON audit_events; DROP FUNCTION subject_fixture_refuse_receipt()')
    }
  })

  it('does not let an uncommitted concurrent grant escape replacement revocation', async () => {
    const actor = identity()
    let entered!: () => void, release!: () => void
    const atAudit = new Promise<void>(resolve => { entered = resolve })
    const continueGrant = new Promise<void>(resolve => { release = resolve })
    const paused = { connect: async () => {
      const client = await pool.connect()
      const query = client.query.bind(client), oldRelease = client.release.bind(client)
      client.query = (async (text: string, values: unknown[] = []) => {
        if (text.startsWith('INSERT INTO audit_events') && values[2] === 'platform_actor.granted') { entered(); await continueGrant }
        return query(text, values)
      }) as typeof client.query
      client.release = error => { client.query = query as typeof client.query; oldRelease(error) }
      return client
    } } as unknown as Pool
    const granting = grantPlatformActor(paused, { ...actor, capability: 'audit.read', ...change })
    await atAudit
    let completed = false
    const revoking = revokeAllPlatformActors(pool, change).then(value => { completed = true; return value })
    try {
      // Wait until the second transaction has either finished or is genuinely blocked in PostgreSQL.
      for (let n = 0; n < 100; n++) {
        if (completed || (await pool.query("SELECT 1 FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'")).rowCount) break
        await new Promise(resolve => setTimeout(resolve, 10))
      }
    } finally { release() }
    await granting
    await revoking
    expect(await actorHasCapability(pool, actor, 'audit.read')).toBe(false)
  })
})
