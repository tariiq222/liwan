import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { transaction } from '../../db.js'
import { writeSourceStatus } from '../../entitlements/lifecycle.js'
import { switchSource } from '../../entitlements/source.js'
import { insertRelease, markApplied } from '../../entitlements/store.js'
import { recoverDeliveries } from '../delivery-recovery.js'
import { billingSourceReleaseSink } from '../release-sink.js'
import { applySnapshot } from '../snapshot-store.js'
import { MAPPING, seedTenant, snapshotOf } from './support.js'

const suite = url ? describe : describe.skip
const MINUTE = 60_000
const entitlement = (n: number) => ({ modules: ['liwan_core'], features: { 'tasks.enabled': true }, digest: String(n).padStart(64, '0'), compiler_version: 1 })

suite('billing source: delivery retries and the release sink', () => {
  const pool = new Pool({ connectionString: url })
  let counter = 0
  const nextId = () => Date.now() * 10 + ++counter
  const at = (minutes: number) => new Date(Date.UTC(2027, 0, 1) + minutes * MINUTE)

  beforeAll(async () => { await setup(pool) })
  afterAll(async () => {
    // Nothing is left open for the suites that share this database.
    await pool.query("UPDATE shared_jobs SET state='failed',lease_until=NULL WHERE reason='recovery test' AND state IN ('queued','running','needs_intervention')")
    await pool.end()
  })

  /** A workspace this source feeds, with its Liwan subscription bound and one authorized, unapplied release. */
  async function workspace() {
    const tenant = await seedTenant(pool, 'billing_source'), subscription = nextId()
    await transaction(pool, client => applySnapshot(client, snapshotOf({ id: subscription, revision: 1, status: 'active' }), 'event', { mapping: MAPPING, now: () => new Date() }))
    await pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [subscription, tenant])
    const release = { id: randomUUID(), tenantId: tenant, source: 'billing_source' as const, revisionId: randomUUID(), entitlement: entitlement(5) }
    await insertRelease(pool, release)
    return { tenant, subscription, release }
  }
  async function failedJob(w: Awaited<ReturnType<typeof workspace>>, journal: object = { stage: 'needs_intervention', error_code: 'observed_mismatch', may_have_written: true }) {
    const id = randomUUID()
    await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,journal)
      VALUES($1,$2,$5,$3,repeat('a',64),'test',1,'recovery test','needs_intervention',$4)`,
    [id, w.tenant, { operation: 'reconfigure', requestId: randomUUID(), authority: { order_id: w.release.id, target_revision_id: w.release.revisionId } }, journal, `recovery-${id}`])
    return id
  }
  const job = async (id: string) => (await pool.query('SELECT state,recovery_attempts,recovery_at FROM shared_jobs WHERE id=$1', [id])).rows[0]
  const fail = (id: string) => pool.query("UPDATE shared_jobs SET state='needs_intervention',recovery_at=NULL WHERE id=$1", [id])
  const issue = async (subscription: number) => (await pool.query("SELECT detail FROM billing_source_issues WHERE kind='delivery_failed' AND subject=$1 AND resolved_at IS NULL", [`subscription:${subscription}`])).rows[0]
  const writeback = async (subscription: number) => (await pool.query("SELECT body FROM billing_source_writebacks WHERE subscription_id=$1 AND kind='delivery'", [subscription])).rows[0]?.body

  describe('recoverDeliveries', () => {
    it('queues the same job again after 5, 15 and 60 minutes, then reports the failure once', async () => {
      const w = await workspace(), id = await failedJob(w)
      await recoverDeliveries(pool, at(0))
      expect(await job(id)).toMatchObject({ state: 'needs_intervention', recovery_attempts: 0 })
      await recoverDeliveries(pool, at(4))
      expect(await job(id)).toMatchObject({ state: 'needs_intervention', recovery_attempts: 0 })
      await recoverDeliveries(pool, at(5))
      expect(await job(id)).toMatchObject({ state: 'queued', recovery_attempts: 1, recovery_at: null })
      let clock = 5
      for (const [attempts, wait] of [[2, 15], [3, 60]] as const) {
        await fail(id)
        await recoverDeliveries(pool, at(clock))
        expect((await job(id)).recovery_at).toEqual(at(clock + wait))
        clock += wait
        await recoverDeliveries(pool, at(clock))
        expect(await job(id)).toMatchObject({ state: 'queued', recovery_attempts: attempts })
      }
      await fail(id)
      expect(await issue(w.subscription)).toBeUndefined()
      await recoverDeliveries(pool, at(clock))
      expect(await job(id)).toMatchObject({ state: 'needs_intervention', recovery_attempts: 3 })
      expect(await issue(w.subscription)).toEqual({ detail: { code: 'observed_mismatch' } })
      expect(await writeback(w.subscription)).toEqual({ state: 'failed', reason: 'delivery_failed' })
      // The scan skips a job whose retries ended and whose failure was reported.
      await pool.query("UPDATE billing_source_writebacks SET body=body||'{\"state\":\"pending\"}' WHERE subscription_id=$1", [w.subscription])
      await recoverDeliveries(pool, at(clock + 600))
      expect(await writeback(w.subscription)).toMatchObject({ state: 'pending' })
    })

    it('does not report failed to Liwan once the workspace has run a delivery', async () => {
      const w = await workspace()
      const earlier = { ...w.release, id: randomUUID(), revisionId: randomUUID(), entitlement: entitlement(4) }
      await insertRelease(pool, earlier)
      await markApplied(pool, earlier.id)
      const id = await failedJob(w)
      await pool.query('UPDATE shared_jobs SET recovery_attempts=3 WHERE id=$1', [id])
      await recoverDeliveries(pool, at(0))
      expect(await issue(w.subscription)).toEqual({ detail: { code: 'observed_mismatch' } })
      expect(await writeback(w.subscription)).not.toMatchObject({ state: 'failed' })
    })

    it('closes a job the tenant refused before any write, so a fresh release can follow', async () => {
      const w = await workspace(), id = await failedJob(w, { stage: 'needs_intervention', error_code: 'stale_target', may_have_written: false })
      await pool.query('UPDATE billing_source_subscriptions SET evaluated_at=now() WHERE subscription_id=$1', [w.subscription])
      await recoverDeliveries(pool, at(0))
      expect((await job(id)).state).toBe('failed')
      expect((await pool.query('SELECT evaluated_at FROM billing_source_subscriptions WHERE subscription_id=$1', [w.subscription])).rows[0].evaluated_at).toBeNull()
    })

    it('closes a job refused for its use whatever an earlier attempt wrote: the tenant still runs the revision before', async () => {
      const w = await workspace(), id = await failedJob(w, { stage: 'needs_intervention', error_code: 'downgrade_below_usage', may_have_written: true })
      await recoverDeliveries(pool, at(0))
      expect((await job(id)).state).toBe('failed')
      expect(await issue(w.subscription)).toBeUndefined()
    })

    it.each([['reported already', 'infinity'], ['waiting for its retry', '2027-01-02T00:00:00Z']])('closes a job refused for its use that is %s', async (_label, recoveryAt) => {
      const w = await workspace(), id = await failedJob(w, { stage: 'needs_intervention', error_code: 'downgrade_below_usage', may_have_written: true })
      await pool.query('UPDATE shared_jobs SET recovery_attempts=3,recovery_at=$2 WHERE id=$1', [id, recoveryAt])
      await recoverDeliveries(pool, at(0))
      expect((await job(id)).state).toBe('failed')
    })

    it('closes every open delivery of an ended workspace: reported already, queued again, or applied before its job was closed', async () => {
      const reported = await workspace(), queued = await workspace(), landed = await workspace(), live = await workspace()
      const ids = [await failedJob(reported), await failedJob(queued), await failedJob(landed)], liveJob = await failedJob(live)
      await pool.query('UPDATE shared_jobs SET recovery_attempts=3 WHERE id=$1', [ids[0]])
      await recoverDeliveries(pool, at(0))
      expect(await issue(reported.subscription)).toBeDefined()
      await pool.query("UPDATE shared_jobs SET state='queued' WHERE id=ANY($1::uuid[])", [[ids[1], liveJob]])
      await markApplied(pool, landed.release.id)
      for (const w of [reported, queued, landed]) await transaction(pool, client => writeSourceStatus(client, 'billing_source', w.tenant, { status: 'ended' }))
      await recoverDeliveries(pool, at(0))
      for (const id of ids) expect((await job(id)).state).toBe('failed')
      expect((await job(liveJob)).state).toBe('queued')
      expect(await issue(reported.subscription)).toBeUndefined()
    })

    it('leaves a refusal that may have written to the retry schedule', async () => {
      const w = await workspace(), id = await failedJob(w, { stage: 'needs_intervention', error_code: 'stale_target', may_have_written: true })
      await recoverDeliveries(pool, at(0))
      expect(await job(id)).toMatchObject({ state: 'needs_intervention' })
      expect((await job(id)).recovery_at).toEqual(at(5))
    })

    it('skips the jobs of a tenant another source feeds', async () => {
      const moved = await workspace()
      await transaction(pool, client => switchSource(client, { tenantId: moved.tenant, to: 'manual', actor: 'tester', reason: 'recovery test' }))
      const movedJob = await failedJob(moved)
      await recoverDeliveries(pool, at(0))
      expect((await job(movedJob)).recovery_at).toBeNull()
    })

    it('closes the job of a revoked release the tenant never got, and reports one that may have written without running it again', async () => {
      const refused = await workspace(), written = await workspace()
      const refusedJob = await failedJob(refused, { stage: 'needs_intervention', error_code: 'order_not_released', may_have_written: false }), writtenJob = await failedJob(written)
      await pool.query('UPDATE entitlement_releases SET authorized=false WHERE id=ANY($1::uuid[])', [[refused.release.id, written.release.id]])
      await pool.query('UPDATE billing_source_subscriptions SET evaluated_at=now() WHERE subscription_id=$1', [refused.subscription])
      await recoverDeliveries(pool, at(0))
      expect((await job(refusedJob)).state).toBe('failed')
      expect((await pool.query('SELECT evaluated_at FROM billing_source_subscriptions WHERE subscription_id=$1', [refused.subscription])).rows[0].evaluated_at).toBeNull()
      expect(await issue(written.subscription)).toEqual({ detail: { code: 'observed_mismatch' } })
      await recoverDeliveries(pool, at(600))
      expect(await job(writtenJob)).toMatchObject({ state: 'needs_intervention', recovery_attempts: 0 })
    })
  })

  describe('billingSourceReleaseSink', () => {
    const jobFor = (tenant: string, orderId: string, target: string) =>
      ({ controlTenantId: tenant, authority: { order_id: orderId, target_revision_id: target } }) as unknown as SharedReconfigureJob
    const verify = (j: SharedReconfigureJob) => transaction(pool, client => billingSourceReleaseSink.verifyTarget(client, j))

    it('accepts only the newest authorized release', async () => {
      const w = await workspace()
      await verify(jobFor(w.tenant, w.release.id, w.release.revisionId))
      const newer = { ...w.release, id: randomUUID(), revisionId: randomUUID(), entitlement: entitlement(6) }
      await insertRelease(pool, newer)
      await expect(verify(jobFor(w.tenant, w.release.id, w.release.revisionId))).rejects.toThrow('stale_target')
      await expect(verify(jobFor(w.tenant, newer.id, w.release.revisionId))).rejects.toThrow('stale_target')
      await verify(jobFor(w.tenant, newer.id, newer.revisionId))
    })

    it('refuses a tenant no Liwan subscription is bound to', async () => {
      const tenant = await seedTenant(pool, 'billing_source')
      await expect(verify(jobFor(tenant, randomUUID(), randomUUID()))).rejects.toThrow('order_not_released')
    })

    it('records the applied release and writes the delivery back with the workspace URL, closing the delivery hold and leaving the failure to the evaluation it asks for', async () => {
      const w = await workspace()
      await pool.query("UPDATE billing_source_subscriptions SET hold='delivery_failed',held_since=now(),delivery_attempts=1,delivery_attempts_key='1:mapping:'||$2 WHERE subscription_id=$1", [w.subscription, w.release.entitlement.digest])
      await pool.query("INSERT INTO billing_source_issues(id,kind,subject) VALUES($1,'delivery_failed',$2)", [randomUUID(), `subscription:${w.subscription}`])
      await billingSourceReleaseSink.applied(pool, { releaseId: w.release.id } as never)
      const host = (await pool.query('SELECT host FROM shared_registry_bindings WHERE control_tenant_id=$1', [w.tenant])).rows[0].host
      expect(await writeback(w.subscription)).toEqual({ state: 'delivered', workspace_url: `https://${host}` })
      expect(await issue(w.subscription)).toBeDefined()
      expect((await pool.query('SELECT hold,evaluated_at FROM billing_source_subscriptions WHERE subscription_id=$1', [w.subscription])).rows[0]).toEqual({ hold: null, evaluated_at: null })
      expect((await pool.query('SELECT applied_release_id FROM entitlement_state WHERE control_tenant_id=$1', [w.tenant])).rows[0].applied_release_id).toBe(w.release.id)
    })

    it('puts a delivery whose claim expired before it was recorded back in the queue, for an authorized release of this source only', async () => {
      const own = await workspace(), revoked = await workspace()
      await pool.query('UPDATE entitlement_releases SET authorized=false WHERE id=$1', [revoked.release.id])
      const unstarted = async (w: typeof own) => {
        const id = await failedJob(w, null as never)
        await pool.query('UPDATE shared_jobs SET attempt_id=$2,journal=NULL WHERE id=$1', [id, randomUUID()])
        return id
      }
      const ownJob = await unstarted(own), revokedJob = await unstarted(revoked)
      await billingSourceReleaseSink.requeueUnstarted!(pool)
      expect((await job(ownJob)).state).toBe('queued')
      expect((await job(revokedJob)).state).toBe('needs_intervention')
    })
  })
})
