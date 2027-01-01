import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { createRelease } from '../../commercial/catalog-releases.js'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { transaction } from '../../db.js'
import { writeSourceStatus } from '../../entitlements/lifecycle.js'
import type { ObserveRunner } from '../../shared/subscription-reconcile.js'
import { DELIVERY_EFFECT_OVER_SECONDS, lockStoppedDelivery, settleDelivery } from '../delivery-settlement.js'
import { deliveryWorkspaces, inbox, MINUTE, type Workspace } from './delivery-workspace.js'
import { endAttemptsEarlier, observationOf } from './settlement-support.js'
import { NO_PRODUCTS } from './support.js'

const suite = url ? describe : describe.skip
const actor = { issuer: 'operator', actorUid: 0 }

suite('billing source: an operator settles a stopped delivery', () => {
  const pool = new Pool({ connectionString: url })
  const { workspace, close } = deliveryWorkspaces(pool)

  beforeAll(async () => {
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: version, reason: 'delivery settlement tests' }, NO_PRODUCTS)
  })
  afterAll(close)

  /** The open job of the workspace, which its tests stop. */
  const openJob = async (w: Workspace) => (await w.jobs()).at(-1)!.id
  const withdraw = (w: Workspace) => pool.query('UPDATE entitlement_releases SET authorized=false WHERE control_tenant_id=$1 AND applied_at IS NULL', [w.tenantId])
  /** Stops the delivery of a second change after the tenant may have written, long enough ago. `landed`: whether the write stands. */
  async function stopped({ landed = true, authorized = true, first = false, over = DELIVERY_EFFECT_OVER_SECONDS + 1 } = {}) {
    const w = await workspace(inbox(), { delivered: !first })
    const before = { ...w.odoo }
    if (!first) await w.change(inbox(5))
    await expect(w.run(async () => { throw new Error('effect_timeout') })).rejects.toThrow('effect_timeout')
    if (!landed) Object.assign(w.odoo, before)
    if (!authorized) await withdraw(w)
    const job = await openJob(w)
    await endAttemptsEarlier(pool, job, over)
    return { ...w, job }
  }
  type Stopped = Awaited<ReturnType<typeof stopped>>
  /** Stops the delivery after its release was recorded as applied and before its job was verified. */
  async function appliedOnly() {
    const w = await workspace(inbox())
    await w.change(inbox(5))
    const refusing = new Proxy(pool, { get(target, key) {
      if (key === 'query') return async (sql: string, values: unknown[]) => { if (sql.includes('commercial_expiry_supported')) throw new Error('completion_refused'); return target.query(sql, values) }
      const value = Reflect.get(target, key, target)
      return typeof value === 'function' ? value.bind(target) : value
    } })
    await expect(w.run(undefined, refusing)).rejects.toThrow('completion_refused')
    const job = await openJob(w)
    await endAttemptsEarlier(pool, job)
    return { ...w, job }
  }

  const rows = async (w: Workspace) => ({
    jobs: (await pool.query('SELECT * FROM shared_jobs WHERE control_tenant_id=$1 ORDER BY id', [w.tenantId])).rows,
    releases: (await pool.query('SELECT * FROM entitlement_releases WHERE control_tenant_id=$1 ORDER BY id', [w.tenantId])).rows,
    state: (await pool.query('SELECT * FROM entitlement_state WHERE control_tenant_id=$1', [w.tenantId])).rows,
    subscription: (await pool.query('SELECT * FROM billing_source_subscriptions WHERE control_tenant_id=$1', [w.tenantId])).rows,
    writebacks: (await pool.query('SELECT * FROM billing_source_writebacks WHERE subscription_id=$1', [w.id])).rows,
  })
  const audits = async (job: string) => (await pool.query("SELECT actor,reason,metadata FROM audit_events WHERE subject=$1 AND action='shared_job.recovery_observed'", [job])).rows
  const releaseOfJob = async (job: string) => (await pool.query("SELECT r.* FROM entitlement_releases r JOIN shared_jobs j ON r.id::text=j.payload#>>'{authority,order_id}' WHERE j.id=$1", [job])).rows[0]
  const jobRow = async (job: string) => (await pool.query('SELECT * FROM shared_jobs WHERE id=$1', [job])).rows[0]
  const deps = (observe: ObserveRunner | undefined) => ({ observe, actor, reason: 'Read the tenant on the host', authorize: async () => {}, onSettled: vi.fn(async () => {}) })
  const settle = (w: Stopped, observe: ObserveRunner = async () => observationOf(w)) => settleDelivery(pool, w.job, deps(observe))
  /** Refused with this code, at the request as at the settlement, and nothing was written or asked of the host. */
  async function refused(w: Stopped, code: string) {
    const before = await rows(w), input = deps(vi.fn(async () => observationOf(w)))
    expect(await transaction(pool, client => lockStoppedDelivery(client, w.job))).toEqual({ refused: code })
    await expect(settleDelivery(pool, w.job, input)).rejects.toThrow(code)
    expect(input.observe).not.toHaveBeenCalled()
    expect(input.onSettled).not.toHaveBeenCalled()
    expect(await rows(w)).toEqual(before)
    expect(await audits(w.job)).toEqual([])
  }

  describe('a tenant that runs the target', () => {
    it.each([true, false])('records the release as applied and the job as verified, authorized=%s', async authorized => {
      const w = await stopped({ authorized }), input = deps(vi.fn(async () => observationOf(w)))
      const { payload } = await jobRow(w.job)
      expect(await settleDelivery(pool, w.job, input)).toBe('verified')
      expect(input.observe).toHaveBeenCalledExactlyOnceWith({ tenant_id: w.tenantId, database: payload.binding.database, quiet: true })
      expect(input.onSettled).toHaveBeenCalledExactlyOnceWith(expect.anything(), 'verified')
      const release = await releaseOfJob(w.job)
      expect(release.applied_at).not.toBeNull()
      // Recording what the tenant runs never authorizes it again.
      expect(release.authorized).toBe(authorized)
      expect((await rows(w)).state[0]).toMatchObject({ applied_release_id: release.id })
      expect(await jobRow(w.job)).toMatchObject({ state: 'verified', lease_until: null, journal: { stage: 'verified', operation_id: payload.authority.operation_id },
        receipt: { settled: true, order_id: release.id, database: payload.binding.database, target_revision_id: release.revision_id, observed_entitlement_digest: release.entitlement.digest, observed_at: expect.any(String) } })
      expect(await audits(w.job)).toEqual([{ actor: expect.any(String), reason: 'Read the tenant on the host', metadata: {
        attempt_id: expect.any(String), fence: 1, previous_revision_id: w.before.revision, target_revision_id: release.revision_id, observed_revision_id: release.revision_id, observed_digest: release.entitlement.digest } }])
    })

    it('verifies the job of a release that is applied already and leaves the release as it was', async () => {
      const w = await appliedOnly(), release = await releaseOfJob(w.job)
      expect(release.applied_at).not.toBeNull()
      expect(await settle(w)).toBe('verified')
      expect((await jobRow(w.job)).state).toBe('verified')
      expect(await releaseOfJob(w.job)).toEqual(release)
    })

    it('lets a waiting change go out and the next evaluation close the failure', async () => {
      const w = await stopped()
      await w.change(inbox(7))
      expect(await w.row()).toMatchObject({ hold: 'delivery_failed' })
      expect(await w.issue()).toBeDefined()
      expect(await settle(w)).toBe('verified')
      expect(await w.row()).toMatchObject({ evaluated_at: null })
      await w.evaluate()
      expect(await w.issue()).toBeUndefined()
      await w.run()
      expect(w.odoo.features).toMatchObject({ 'inbox.channels': 7 })
      await w.evaluate()
      expect(await w.row()).toMatchObject({ hold: null })
    })

    it('reports the first delivery of a workspace to Liwan', async () => {
      const w = await stopped({ first: true })
      expect(await settle(w)).toBe('verified')
      expect((await rows(w)).writebacks.find(row => row.kind === 'delivery')?.body).toMatchObject({ state: 'delivered' })
    })

    it('sends the live AI values when the tenant holds others, and nothing when it holds them', async () => {
      const current = await stopped(), older = await stopped()
      await settle(current)
      expect((await current.jobs()).filter(job => job.state === 'queued')).toEqual([])
      await settle(older, async () => { const seen = observationOf(older); return { ...seen, features: { ...seen.features, 'ai.balance.granted': 12345 } } })
      const queued = (await older.jobs()).filter(job => job.state === 'queued')
      expect(queued).toHaveLength(1)
      expect((await jobRow(queued[0]!.id)).payload.authority).toMatchObject({ ai_push: true, target_revision_id: older.odoo.revision })
    })
  })

  describe('a tenant that runs the revision before', () => {
    it.each([true, false])('closes the job and the next evaluation delivers a fresh release, authorized=%s', async authorized => {
      const w = await stopped({ landed: false, authorized }), input = deps(async () => observationOf(w))
      expect(await settleDelivery(pool, w.job, input)).toBe('not_applied')
      expect(input.onSettled).toHaveBeenCalledExactlyOnceWith(expect.anything(), 'not_applied')
      expect(await releaseOfJob(w.job)).toMatchObject({ applied_at: null, authorized })
      expect(await jobRow(w.job)).toMatchObject({ state: 'failed', receipt: null })
      expect(await w.row()).toMatchObject({ evaluated_at: null })
      // A release of the same content that failed is followed by a fresh one after five minutes.
      await w.evaluateAt(new Date(Date.now() + 6 * MINUTE))
      const fresh = (await w.jobs()).at(-1)!
      expect(fresh.id).not.toBe(w.job)
      expect(fresh).toMatchObject({ state: 'queued' })
      expect((await jobRow(fresh.id)).payload.authority.previous_revision_id).toBe(w.odoo.revision)
      await w.run()
      expect(w.odoo.features).toMatchObject({ 'inbox.channels': 5 })
      await w.evaluate()
      expect(await w.row()).toMatchObject({ hold: null })
    })

    it('closes the first delivery of a workspace that has no revision yet', async () => {
      const w = await stopped({ first: true, landed: false })
      expect(w.odoo.revision).toBeNull()
      expect(await settle(w)).toBe('not_applied')
      expect((await jobRow(w.job)).state).toBe('failed')
    })
  })

  describe('a tenant whose answer settles nothing', () => {
    it.each<[string, (w: Workspace) => object]>([
      ['the target with another digest', () => ({ commercial_digest: 'f'.repeat(64) })],
      ['the target without one of its modules', w => ({ modules: w.odoo.modules.slice(1) })],
      ['the target with one different feature', w => ({ features: { ...w.odoo.features, 'inbox.channels': 6 } })],
      ['the target with another expiry revision', w => ({ commercial_valid_until_revision: w.odoo.validUntilRevision + 1 })],
      ['a revision nobody knows', () => ({ commercial_revision_id: randomUUID() })],
      ['no revision at all', () => ({ commercial_revision_id: null, commercial_digest: null })],
    ])('leaves everything as it is: %s', async (_what, over) => {
      const w = await stopped(), before = await rows(w), input = deps(async () => ({ ...observationOf(w), ...over(w) }))
      expect(await settleDelivery(pool, w.job, input)).toBe('still_needs_intervention')
      expect(input.onSettled).not.toHaveBeenCalled()
      expect(await rows(w)).toEqual(before)
      expect(await audits(w.job)).toHaveLength(1)
    })

    it('leaves the job of an applied release that the tenant does not run', async () => {
      const w = await appliedOnly()
      Object.assign(w.odoo, w.before)
      const before = await rows(w)
      expect(await settle(w)).toBe('still_needs_intervention')
      expect(await rows(w)).toEqual(before)
    })
  })

  describe('refusals', () => {
    it('refuses a job the scheduler still resumes', async () => {
      const w = await stopped()
      await pool.query("UPDATE shared_jobs SET journal=journal||'{\"stage\":\"started\"}' WHERE id=$1", [w.job])
      await refused(w, 'shared_effect_may_still_run')
    })

    it('refuses while the effect of the last attempt can still run on the host', async () => {
      await refused(await stopped({ over: DELIVERY_EFFECT_OVER_SECONDS - 30 }), 'shared_effect_may_still_run')
    })

    const leaseExpired = (job: string) => pool.query("INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,'shared-worker','shared_job.lease_expired',$2,'Lease expired')", [randomUUID(), job])
    /** A claim whose worker died before it recorded its start: nothing ran, and only the lease sweep said so. */
    async function neverStarted(audited: boolean) {
      const w = await workspace(inbox())
      await w.change(inbox(5))
      const job = await openJob(w)
      await pool.query("UPDATE shared_jobs SET state='needs_intervention',attempt_id=$2,fence=2 WHERE id=$1", [job, randomUUID()])
      if (audited) await leaseExpired(job)
      await withdraw(w)
      return { ...w, job }
    }
    it('counts the wait from an expired lease when nothing else ended the attempt', async () => {
      const w = await neverStarted(true)
      await refused(w, 'shared_effect_may_still_run')
      await endAttemptsEarlier(pool, w.job)
      expect(await settle(w)).toBe('not_applied')
    })
    it('refuses a job when nothing says its attempt ended', async () => {
      await refused(await neverStarted(false), 'shared_effect_may_still_run')
    })
    it('counts the wait from the newest end of an attempt', async () => {
      const w = await stopped()
      await leaseExpired(w.job)
      await refused(w, 'shared_effect_may_still_run')
    })

    const otherJob = (w: Workspace, payload: object) => pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,lease_until)
      VALUES($1::uuid,$2,$1::uuid::text,$3,repeat('a',64),'test',1,'settlement test','running',now()+interval '1 hour')`, [randomUUID(), w.tenantId, payload])
    it('refuses while another job of the tenant runs, and not for its on-demand backup', async () => {
      const busy = await stopped(), capturing = await stopped()
      try {
        await otherJob(busy, { operation: 'reconfigure', authority: { ai_push: true } })
        await refused(busy, 'shared_effect_may_still_run')
        await otherJob(capturing, { operation: 'capture' })
        expect(await settle(capturing)).toBe('verified')
      } finally { await pool.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE reason='settlement test' AND state='running'") }
    })

    it('refuses an ended workspace, which the recovery closes by itself', async () => {
      const w = await stopped()
      await transaction(pool, client => writeSourceStatus(client, 'billing_source', w.tenantId, { status: 'ended' }))
      await refused(w, 'tenant_ended')
    })

    it('refuses a workspace that is closed for maintenance', async () => {
      const w = await stopped()
      await pool.query('UPDATE shared_registry_bindings SET enabled=false,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [w.tenantId])
      await refused(w, 'tenant_binding_mismatch')
    })
    it('does not mind a route that was published again', async () => {
      const w = await stopped()
      await pool.query('UPDATE shared_registry_bindings SET registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [w.tenantId])
      expect(await settle(w)).toBe('verified')
    })

    it('refuses a delivery whose recorded base moved', async () => {
      const w = await stopped()
      await pool.query('UPDATE entitlement_state SET applied_release_id=NULL WHERE control_tenant_id=$1', [w.tenantId])
      await refused(w, 'stale_target')
    })

    it('refuses a job that is not stopped, one of another kind and one whose payload is not the one it was queued with', async () => {
      const queued = await workspace(inbox(), { delivered: false })
      await refused({ ...queued, job: await openJob(queued) }, 'shared_job_not_recoverable')
      for (const [over, code] of [[{ restore: true, restoreId: randomUUID() }, 'shared_job_not_recoverable'], [{ host: 'other.example.test' }, 'shared_job_identity_corrupt'], [{ host: 7 }, 'shared_job_identity_corrupt']] as const) {
        const w = await stopped(), job = randomUUID()
        await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,journal)
          SELECT $1::uuid,control_tenant_id,$1::uuid::text,payload||$3::jsonb,payload_digest,issuer,actor_uid,reason,state,journal FROM shared_jobs WHERE id=$2`, [job, w.job, over])
        await refused({ ...w, job }, code)
      }
    })
  })

  describe('a tenant that cannot be read, and everything that happens meanwhile', () => {
    it('passes on the code of a refused observation with nothing written', async () => {
      const w = await stopped(), before = await rows(w)
      await expect(settle(w, async () => { throw new Error('runtime_writer_present') })).rejects.toThrow('runtime_writer_present')
      await expect(settleDelivery(pool, w.job, deps(undefined))).rejects.toThrow('shared_adapter_unavailable')
      expect(await rows(w)).toEqual(before)
      expect(await audits(w.job)).toEqual([])
    })

    it('gives up when the job was queued again while the tenant was read', async () => {
      const w = await stopped()
      await expect(settle(w, async () => {
        // The statement of the retry schedule (`recoverDeliveries`), which other suites' stopped jobs would keep waiting.
        await pool.query("UPDATE shared_jobs SET state='queued',recovery_attempts=recovery_attempts+1,recovery_at=NULL,lease_until=NULL WHERE id=$1", [w.job])
        return observationOf(w)
      })).rejects.toThrow('shared_lease_lost')
      expect(await jobRow(w.job)).toMatchObject({ state: 'queued', receipt: null })
      expect(await audits(w.job)).toEqual([])
    })

    it('checks the conditions again after the read', async () => {
      const w = await stopped()
      await expect(settle(w, async () => {
        await pool.query('UPDATE shared_registry_bindings SET enabled=false,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [w.tenantId])
        return observationOf(w)
      })).rejects.toThrow('tenant_binding_mismatch')
      expect((await jobRow(w.job)).state).toBe('needs_intervention')
    })

    it('holds no lock while the tenant is read', async () => {
      const w = await stopped()
      expect(await settle(w, async () => {
        await transaction(pool, client => client.query('SELECT 1 FROM shared_jobs WHERE id=$1 FOR UPDATE NOWAIT', [w.job]))
        await transaction(pool, client => client.query('SELECT 1 FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR UPDATE NOWAIT', [w.tenantId]))
        return observationOf(w)
      })).toBe('verified')
    })

    it.each(['authorize', 'onSettled'] as const)('writes nothing when %s throws, and settles on the next pass', async step => {
      for (const landed of [true, false]) {
        const w = await stopped({ landed }), before = await rows(w)
        await expect(settleDelivery(pool, w.job, { ...deps(async () => observationOf(w)), [step]: async () => { throw new Error('refused_by_caller') } })).rejects.toThrow('refused_by_caller')
        expect(await rows(w)).toEqual(before)
        expect(await audits(w.job)).toEqual([])
        expect(await settle(w)).toBe(landed ? 'verified' : 'not_applied')
      }
    })

    it('settles once when two workers read the tenant together', async () => {
      const w = await stopped()
      let arrived = 0, go: () => void = () => {}
      const both = new Promise<void>(resolve => { go = resolve })
      const observe: ObserveRunner = async () => { if (++arrived === 2) go(); await both; return observationOf(w) }
      const results = await Promise.allSettled([settle(w, observe), settle(w, observe)])
      expect(results.map(result => result.status).sort()).toEqual(['fulfilled', 'rejected'])
      expect(results.find(result => result.status === 'rejected')).toMatchObject({ reason: { message: 'shared_lease_lost' } })
      expect(await audits(w.job)).toHaveLength(1)
    })

    it('does not deadlock with evaluations of the same subscription', async () => {
      const w = await stopped({ landed: false })
      const [outcome] = await Promise.all([settle(w), w.evaluate(), w.evaluate()])
      expect(outcome).toBe('not_applied')
    })
  })
})
