import { identityOf } from '../platform/__tests__/helpers.js'
// Real PostgreSQL: a Liwan user of the platform API (issuer 'platform') asks for a stuck shared job's recovery or abandonment, and the
// worker reads the user's `operations.manage` grant again before it carries the request out. No other gate accepts that actor.
// Gated on CONTROL_TEST_DATABASE_URL.
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool, type PoolClient } from 'pg'
import { randomUUID } from 'node:crypto'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { migrate, transaction } from '../db.js'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { grantPlatformActor, platformJobActor, revokePlatformActor } from '../platform/actors.js'
import { processJobAbandonments, requestSharedJobAbandon } from '../shared/job-abandon.js'
import { processJobRecoveries, requestSharedJobRecovery } from '../shared/job-recovery.js'
import { enqueueSharedJob, requireJobAuthority, requireJobRequestAuthority } from '../shared/job-store.js'
import type { SharedFencedAdapter } from '../shared/job-worker.js'
import { approveOdooRestore } from '../shared/odoo-backup.js'
import { requireOnboardingAuthority } from '../shared/onboarding.js'
import { businessKey, payloadDigest } from '../shared/provisioning.js'
import { publishRegistryMutation } from '../shared/registry-store.js'
import type { SharedRuntimeConfig } from '../shared/runtime-config.js'
import { sharedTenantWithBinding, stuckBackupJob } from './helpers/stuck-shared-job.js'
import { vendorAccount } from './helpers/vendor-session.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
if (url) {
  const parsed = new URL(url)
  if (!['127.0.0.1', 'localhost', '::1'].includes(parsed.hostname) || !/^liwan_control_scratch_[a-z0-9]+$/.test(parsed.pathname.slice(1))) throw new Error('CONTROL_TEST_DATABASE_URL must select a unique loopback liwan_control_scratch database')
}
if (!url) describe.skip('shared job platform actor (requires CONTROL_TEST_DATABASE_URL)', () => {})
else describe('shared job platform actor', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  const vendorOperator = { issuer: vendorActorIssuer('platform-actor-installation'), actorUid: 7 }
  const reason = 'Checked the failure on the host'
  const neverApplied = async () => { throw new Error('never re-executes') }
  const present: SharedFencedAdapter = {
    observe: async job => ({ state: 'present', binding: job.binding, businessKey: businessKey(job), payloadDigest: payloadDigest(job), verified: true }), applyFenced: neverApplied,
  }
  const absent: SharedFencedAdapter = { observe: async () => ({ state: 'absent' }), applyFenced: neverApplied }
  // No vendor account exists for these users: a path that asked for a vendor grant would refuse them.
  let nextUser = 5_000
  const change = { by: 'test:operator', reason: 'Platform actor test' }
  const granted = new Map<number, { grant_id: string; user_id: number }>()
  const grant = async (user: number, capability: 'operations.manage' | 'workspaces.suspend' = 'operations.manage') => { const row = await grantPlatformActor(pool, { ...identityOf(user), capability, ...change }); granted.set(user, row); return row }
  const jobActor = (user: number) => platformJobActor(granted.get(user) ?? { grant_id: randomUUID(), user_id: user })
  const revoke = (user: number) => revokePlatformActor(pool, { ...identityOf(user), capability: 'operations.manage', ...change })
  async function operator() { const user = nextUser++; await grant(user); return user }
  async function stuck() {
    const tenant = await sharedTenantWithBinding(pool, vendorOperator, 'platact')
    return { tenant, id: await stuckBackupJob(pool, tenant, vendorOperator) }
  }
  const jobRow = async (id: string) => (await pool.query('SELECT * FROM shared_jobs WHERE id=$1', [id])).rows[0]
  const audits = async (id: string) => (await pool.query("SELECT actor,action FROM audit_events WHERE subject=$1 AND action LIKE 'shared_job.%' AND action NOT IN ('shared_job.queued','shared_job.lease_expired') ORDER BY created_at", [id])).rows

  const kinds = [
    { kind: 'recovery', table: 'shared_job_recoveries', ask: requestSharedJobRecovery, work: processJobRecoveries, adapter: present, done: 'verified', job: 'verified' },
    { kind: 'abandonment', table: 'shared_job_abandonments', ask: requestSharedJobAbandon, work: processJobAbandonments, adapter: absent, done: 'abandoned', job: 'failed' },
  ] as const
  const requestRow = async (table: string, id: string) => (await pool.query(`SELECT issuer,actor_uid::int AS uid,state,error FROM ${table} WHERE job_id=$1`, [id])).rows[0]

  beforeAll(async () => {
    await migrate(pool)
    await pool.query('TRUNCATE shared_job_abandonments, shared_job_recoveries, shared_job_events, shared_jobs, shared_registry_audit, shared_registry_hosts, shared_registry_bindings, shared_registry_state CASCADE')
    await pool.query('TRUNCATE tenants, catalog_entries CASCADE')
    await pool.query('TRUNCATE vendor_accounts, platform_actors CASCADE')
    await pool.query('TRUNCATE service_nonces, audit_events, operation_events, operations, restore_approvals')
    await pool.query('INSERT INTO shared_registry_state(singleton,revision) VALUES(true,0)')
    await vendorAccount(pool, ['sales_manager', 'operations'], 7)
  })
  afterAll(async () => { await pool.end() })

  describe.each(kinds)('$kind', ({ table, ask, work, adapter, done, job }) => {
    it('is asked for and carried out for a user who holds the platform grant and no vendor grant', async () => {
      const { tenant, id } = await stuck()
      const user = await operator()
      expect(await ask(pool, tenant, id, jobActor(user), reason)).toEqual({ job_id: id, state: 'pending', replay: false })
      expect(await ask(pool, tenant, id, jobActor(user), reason)).toEqual({ job_id: id, state: 'pending', replay: true })
      expect(await requestRow(table, id)).toEqual({ issuer: jobActor(user).issuer, uid: user, state: 'pending', error: null })
      expect(await audits(id)).toHaveLength(1)
      expect((await audits(id))[0]).toMatchObject({ actor: jobActor(user).issuer + `:${user}` })
      expect(await work(pool, adapter)).toBe(1)
      expect(await requestRow(table, id)).toMatchObject({ state: done, error: null })
      expect((await jobRow(id)).state).toBe(job)
    })

    it('ends as failed with the job unchanged when the grant was revoked before the worker ran it', async () => {
      const { tenant, id } = await stuck()
      const user = await operator()
      await ask(pool, tenant, id, jobActor(user), reason)
      const before = await jobRow(id)
      await revoke(user)
      let observed = 0
      await work(pool, { ...adapter, observe: async (...args) => { observed++; return adapter.observe(...args) } })
      expect(observed).toBe(0)
      expect(await requestRow(table, id)).toMatchObject({ state: 'failed', error: 'shared_job_forbidden' })
      expect(await jobRow(id)).toEqual(before)
    })

    it('ends as failed with the job unchanged when the grant is revoked while the effect is observed', async () => {
      const { tenant, id } = await stuck()
      const user = await operator()
      await ask(pool, tenant, id, jobActor(user), reason)
      const before = await jobRow(id)
      await work(pool, { ...adapter, observe: async (...args) => { await revoke(user); return adapter.observe(...args) } })
      expect(await requestRow(table, id)).toMatchObject({ state: 'failed', error: 'shared_job_forbidden' })
      expect(await jobRow(id)).toEqual(before)
    })

    it('is refused, with nothing stored, for a user without the grant, one with another capability and one whose grant was revoked', async () => {
      const { tenant, id } = await stuck()
      const never = nextUser++, other = nextUser++, revoked = await operator()
      await grant(other, 'workspaces.suspend')
      await revoke(revoked)
      for (const user of [never, other, revoked, 7]) await expect(ask(pool, tenant, id, jobActor(user), reason)).rejects.toThrow('shared_job_forbidden')
      expect(await requestRow(table, id)).toBeUndefined()
      expect(await audits(id)).toEqual([])
    })
  })

  /** Resolves once a session waits for a lock another transaction holds on `platform_actors`. */
  async function untilBlocked() {
    for (let attempt = 0; attempt < 100; attempt++) {
      const waiting = await pool.query("SELECT 1 FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query LIKE '%platform_actors%'")
      if (waiting.rowCount) return
      await new Promise(resolve => setTimeout(resolve, 20))
    }
    throw new Error('no session waited for the grant row')
  }

  it('holds the grant until its transaction ends: a revocation waits for it', async () => {
    const tenant = await sharedTenantWithBinding(pool, vendorOperator, 'platlock')
    const user = await operator()
    let revoked = false
    let revocation: Promise<unknown> = Promise.resolve()
    await transaction(pool, async client => {
      await requireJobRequestAuthority(client, tenant, jobActor(user))
      revocation = revoke(user).then(() => { revoked = true })
      await untilBlocked()
      expect(revoked).toBe(false)
    })
    await revocation
    expect(revoked).toBe(true)
  })

  it('waits for a revocation in progress and is then refused', async () => {
    const tenant = await sharedTenantWithBinding(pool, vendorOperator, 'platwait')
    const user = await operator()
    let authority: Promise<unknown> = Promise.resolve()
    await transaction(pool, async client => {
      await client.query("UPDATE platform_actors SET revoked_at=now(),revoked_by='test:operator',revoke_reason='Platform actor test' WHERE user_id=$1 AND revoked_at IS NULL", [user])
      authority = transaction(pool, other => requireJobRequestAuthority(other, tenant, jobActor(user))).then(() => 'accepted', (error: Error) => error.message)
      await untilBlocked()
    })
    expect(await authority).toBe('shared_job_forbidden')
  })

  it('still requires a saas tenant with operations enabled', async () => {
    const disabled = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES ($1,'Paused tenant','saas','shared_managed',$2,false)", [disabled, `paused-${disabled.slice(0, 8)}`])
    const user = await operator()
    await expect(transaction(pool, client => requireJobRequestAuthority(client, disabled, jobActor(user)))).rejects.toThrow('tenant_operations_unavailable')
  })

  it('is refused at every other gate although it holds the grant: job authority, enqueueing, onboarding, a restore approval and a registry publication', async () => {
    const tenant = await sharedTenantWithBinding(pool, vendorOperator, 'platgate')
    const actor = jobActor(await operator())
    const inside = (run: (client: PoolClient) => Promise<unknown>) => transaction(pool, run)
    const jobs = async () => (await pool.query('SELECT count(*)::int AS n FROM shared_jobs')).rows[0].n
    const before = await jobs()
    await expect(inside(client => requireJobAuthority(client, tenant, actor))).rejects.toThrow('shared_job_forbidden')
    await expect(enqueueSharedJob(pool, tenant, actor, { schemaVersion: 1, operation: 'backup', requestId: randomUUID() }, reason)).rejects.toThrow('shared_job_forbidden')
    await expect(inside(client => requireOnboardingAuthority(client, actor))).rejects.toThrow('shared_onboarding_forbidden')
    await expect(approveOdooRestore(pool, {} as SharedRuntimeConfig, actor, tenant, { backup_id: randomUUID(), reason })).rejects.toThrow('shared_job_forbidden')
    const revision = Number((await pool.query('SELECT revision FROM shared_registry_state')).rows[0].revision)
    await expect(publishRegistryMutation(pool, join(await mkdtemp(join(tmpdir(), 'liwan-platgate-')), 'registry.json'), actor,
      { controlTenantId: tenant, expectedSnapshotRevision: revision, target: { host: 'other.live-gate.invalid', tenantId: 'platgate_other', database: 'platgate_other', filestore: 'platgate_other', enabled: true, registryRevision: 2 }, reason })).rejects.toThrow('registry_forbidden')
    expect(await jobs()).toBe(before)
  })
})
