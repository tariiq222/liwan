import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { platformOperationSchema } from '@liwan/commercial-contracts/platform/read'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { transaction } from '../../db.js'
import { allOperations } from '../../operation-feed.js'
import { operationItem } from '../../platform/read/operations.js'
import { assertReleaseAuthority } from '../../entitlements/authority.js'
import { recoverCommercialSystemJobs } from '../../shared/commercial-recovery.js'
import { fakeObserveRunner, reconcileAfterRestore } from '../../shared/subscription-reconcile.js'
import { writeSourceStatus } from '../../entitlements/lifecycle.js'
import { declareWriter, sourceOf, switchSource, type TenantSource } from '../../entitlements/source.js'
import { appliedRevision, insertRelease, markApplied, newestRelease, revokeUnapplied, type ReleaseSource } from '../../entitlements/store.js'
import { seedSubscription } from './source-support.js'
import { seedTenant, NO_PRODUCTS } from './support.js'
import { authorRelease, retireUnapplied } from '../releases.js'
import { grantPermanentEntitlement } from '../../entitlements/manual.js'
import { createRelease } from '../../commercial/catalog-releases.js'

const suite = url ? describe : describe.skip
const entitlement = { modules: ['liwan_core'], features: { 'tasks.enabled': true }, digest: '0'.repeat(64), compiler_version: 1 }

suite('entitlement source guards (schema_100)', () => {
  const pool = new Pool({ connectionString: url })
  beforeAll(async () => { const { version } = await setup(pool); await createRelease(pool, { issuer: 'test', actorUid: 1 }, { catalog_version: version, reason: 'Restore source writer regression' }, NO_PRODUCTS) })
  afterAll(async () => { await pool.end() })

  /** A tenant billing feeds: its state row comes from billing's own trigger, as in production. */
  async function billingTenant() {
    const id = randomUUID(), customer = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Billing','saas','shared_managed',$2,true)", [id, `bs-${id}`])
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Billing customer',$2)", [customer, id])
    const subscription = randomUUID()
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,'active')", [subscription, customer, id])
    return { id, subscription }
  }
  const release = (tenantId: string, source: ReleaseSource) => ({ id: randomUUID(), tenantId, source, revisionId: randomUUID(), entitlement })
  const insert = (tenantId: string, source: ReleaseSource) => insertRelease(pool, release(tenantId, source))
  const state = async (tenantId: string) => (await pool.query('SELECT * FROM entitlement_state WHERE control_tenant_id=$1', [tenantId])).rows[0]
  const switchTo = (tenantId: string, to: Exclude<TenantSource, 'billing'>) => transaction(pool, client => switchSource(client, { tenantId, to, actor: 'tester', reason: 'seam test' }))
  /** Runs one statement as the named writer, in its own transaction. */
  const as = (writer: TenantSource | 'switch', sql: string, params: unknown[]) => transaction(pool, async client => { await declareWriter(client, writer); return client.query(sql, params) })

  it('accepts a release only from the source that feeds its tenant, and a tenant without a state row is billing\'s', async () => {
    const { id: billing } = await billingTenant()
    await insert(billing, 'billing')
    await expect(insert(billing, 'billing_source')).rejects.toThrow('entitlement_source_refused')
    const own = await seedTenant(pool, 'billing_source')
    await insert(own, 'billing_source')
    await expect(insert(own, 'billing')).rejects.toThrow('entitlement_source_refused')
    const bare = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Bare','saas','shared_managed',$2,true)", [bare, `bs-${bare}`])
    await insert(bare, 'billing')
    await expect(insert(bare, 'billing_source')).rejects.toThrow('entitlement_source_refused')
  })

  it('refuses to authorize a release for a source that does not feed the tenant', async () => {
    const tenant = await seedTenant(pool, 'billing_source')
    const mine = release(tenant, 'billing_source')
    await insertRelease(pool, mine)
    await transaction(pool, client => revokeUnapplied(client, tenant, 'billing_source'))
    await switchTo(tenant, 'manual')
    await expect(pool.query('UPDATE entitlement_releases SET authorized=true WHERE id=$1', [mine.id])).rejects.toThrow('entitlement_source_refused')
  })

  it('refuses a status write by any writer but the tenant\'s source, and an insert that names another source', async () => {
    const tenant = await seedTenant(pool, 'billing_source')
    const suspend = "UPDATE entitlement_state SET status='suspended',suspension_reason='non_payment' WHERE control_tenant_id=$1"
    await expect(pool.query(suspend, [tenant])).rejects.toThrow('entitlement_source_refused')
    await expect(as('billing', suspend, [tenant])).rejects.toThrow('entitlement_source_refused')
    await expect(as('manual', suspend, [tenant])).rejects.toThrow('entitlement_source_refused')
    await as('billing_source', suspend, [tenant])
    expect(await state(tenant)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment' })
    const bare = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Bare','saas','shared_managed',$2,true)", [bare, `bs-${bare}`])
    await expect(as('billing', 'INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,$2)', [bare, 'manual'])).rejects.toThrow('entitlement_source_refused')
  })

  it('lets billing write the status of a tenant it feeds and refuses it for a tenant another source feeds', async () => {
    const { id, subscription } = await billingTenant()
    await pool.query("UPDATE subscriptions SET state='suspended',revision=revision+1 WHERE id=$1", [subscription])
    expect(await state(id)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment' })
    await pool.query("UPDATE subscriptions SET state='active',revision=revision+1 WHERE id=$1", [subscription])
    await switchTo(id, 'billing_source')
    // Bookkeeping that asks for no new status goes on; a status it newly asks for is refused.
    await pool.query("UPDATE subscriptions SET renewal_at=NULL,revision=revision+1 WHERE id=$1", [subscription])
    await expect(pool.query("UPDATE subscriptions SET state='suspended',revision=revision+1 WHERE id=$1", [subscription])).rejects.toThrow('entitlement_source_refused')
    expect(await state(id)).toMatchObject({ status: 'active', source: 'billing_source' })
  })

  describe('switchSource', () => {
    it('moves billing to billing_source and between billing_source and manual, recording each change', async () => {
      const { id } = await billingTenant()
      await switchTo(id, 'billing_source')
      await switchTo(id, 'manual')
      await switchTo(id, 'billing_source')
      expect(await sourceOf(pool, id)).toBe('billing_source')
      const rows = (await pool.query('SELECT from_source,to_source,actor,reason FROM entitlement_source_switches WHERE control_tenant_id=$1 ORDER BY created_at,id', [id])).rows
      expect(rows).toEqual([
        { from_source: 'billing', to_source: 'billing_source', actor: 'tester', reason: 'seam test' },
        { from_source: 'billing_source', to_source: 'manual', actor: 'tester', reason: 'seam test' },
        { from_source: 'manual', to_source: 'billing_source', actor: 'tester', reason: 'seam test' },
      ])
    })

    it('refuses an unknown tenant, the same source and an ended tenant', async () => {
      await expect(switchTo(randomUUID(), 'manual')).rejects.toThrow('entitlement_state_missing')
      const tenant = await seedTenant(pool, 'billing_source')
      await expect(switchTo(tenant, 'billing_source')).rejects.toThrow('entitlement_source_unchanged')
      await transaction(pool, client => writeSourceStatus(client, 'billing_source', tenant, { status: 'ended' }))
      await expect(switchTo(tenant, 'manual')).rejects.toThrow('entitlement_source_switch_refused')
    })

    it.each(['dedicated_managed', 'customer_hosted'])('refuses a %s tenant and changes nothing', async hosting => {
      const tenant = await seedTenant(pool, 'manual')
      await pool.query('UPDATE tenants SET hosting_model=$2 WHERE id=$1', [tenant, hosting])
      await expect(switchTo(tenant, 'billing_source')).rejects.toThrow('tenant_hosted_elsewhere')
      expect(await sourceOf(pool, tenant)).toBe('manual')
      expect((await pool.query('SELECT 1 FROM entitlement_source_switches WHERE control_tenant_id=$1', [tenant])).rowCount).toBe(0)
    })

    it('never returns to billing, and changes the source only under the writer switch', async () => {
      const tenant = await seedTenant(pool, 'manual')
      await expect(pool.query("UPDATE entitlement_state SET source='billing_source' WHERE control_tenant_id=$1", [tenant])).rejects.toThrow('entitlement_source_switch_refused')
      await expect(as('manual', "UPDATE entitlement_state SET source='billing_source' WHERE control_tenant_id=$1", [tenant])).rejects.toThrow('entitlement_source_switch_refused')
      await expect(as('switch', "UPDATE entitlement_state SET source='billing' WHERE control_tenant_id=$1", [tenant])).rejects.toThrow('entitlement_source_switch_refused')
      expect(await sourceOf(pool, tenant)).toBe('manual')
    })

    it('waits for a tenant with a delivery job in flight, but not for an AI push', async () => {
      const tenant = await seedTenant(pool, 'billing_source')
      const job = (state: string, authority: object) => pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state)
        VALUES($1,$2,$5,$3,repeat('a',64),'test',1,'seam test',$4)`, [randomUUID(), tenant, { operation: 'reconfigure', requestId: randomUUID(), authority }, state, randomUUID()])
      await job('needs_intervention', { ai_push: true })
      await job('verified', {})
      await switchTo(tenant, 'manual')
      await switchTo(tenant, 'billing_source')
      await job('queued', {})
      await expect(switchTo(tenant, 'manual')).rejects.toThrow('entitlement_source_switch_busy')
      expect(await sourceOf(pool, tenant)).toBe('billing_source')
    })

    it('goes on beside an on-demand backup, and is refused beside any other open job', async () => {
      const add = (tenant: string, operation: string, state: string) => pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state)
        VALUES($1::uuid,$2,$1::text,$3,repeat('a',64),'test',1,'beside a backup',$4)`, [randomUUID(), tenant, { operation, requestId: randomUUID() }, state])
      for (const state of ['queued', 'running']) {
        const tenant = await seedTenant(pool, 'billing_source')
        await add(tenant, 'capture', state)
        await switchTo(tenant, 'manual')
        expect(await sourceOf(pool, tenant)).toBe('manual')
        for (const operation of ['provision', 'backup', 'restore', 'reconfigure']) {
          const other = await seedTenant(pool, 'billing_source')
          await add(other, 'capture', state)
          await add(other, operation, state)
          await expect(switchTo(other, 'manual'), `${operation} ${state}`).rejects.toThrow('entitlement_source_switch_busy')
          expect(await sourceOf(pool, other)).toBe('billing_source')
        }
      }
      // Nothing is left open for the suites that share this database.
      await pool.query("UPDATE shared_jobs SET state='failed' WHERE reason='beside a backup'")
    })

    it('revokes the old source\'s unapplied releases and keeps the applied one', async () => {
      const tenant = await seedTenant(pool, 'billing_source')
      const applied = release(tenant, 'billing_source'), pending = release(tenant, 'billing_source')
      await insertRelease(pool, applied)
      await markApplied(pool, applied.id)
      await insertRelease(pool, pending)
      await switchTo(tenant, 'manual')
      const rows = (await pool.query('SELECT id,authorized FROM entitlement_releases WHERE control_tenant_id=$1', [tenant])).rows
      expect(rows.find(r => r.id === pending.id).authorized).toBe(false)
      expect(rows.find(r => r.id === applied.id).authorized).toBe(true)
    })
  })

  describe('writeSourceStatus', () => {
    const write = (tenant: string, source: TenantSource, wanted: Parameters<typeof writeSourceStatus>[3]) => transaction(pool, client => writeSourceStatus(client, source, tenant, wanted))

    it('writes a change once and writes nothing for another source\'s tenant', async () => {
      const tenant = await seedTenant(pool, 'billing_source')
      expect(await write(tenant, 'billing_source', { status: 'active' })).toBe(false)
      expect(await write(tenant, 'billing_source', { status: 'suspended', reason: 'non_payment' })).toBe(true)
      expect(await write(tenant, 'billing_source', { status: 'suspended', reason: 'non_payment' })).toBe(false)
      expect(await write(tenant, 'manual', { status: 'active' })).toBe(false)
      expect(await write(tenant, 'billing_source', { status: 'active' })).toBe(true)
      expect(await state(tenant)).toMatchObject({ status: 'active', suspension_reason: null })
    })

    it('leaves a vendor lockout alone except to end it, and an ended tenant never changes', async () => {
      const tenant = await seedTenant(pool, 'billing_source')
      await as('billing_source', "UPDATE entitlement_state SET status='suspended',suspension_reason='vendor' WHERE control_tenant_id=$1", [tenant])
      expect(await write(tenant, 'billing_source', { status: 'active' })).toBe(false)
      expect(await write(tenant, 'billing_source', { status: 'suspended', reason: 'non_payment' })).toBe(false)
      expect(await write(tenant, 'billing_source', { status: 'ended' })).toBe(true)
      const ended = await state(tenant)
      expect(ended).toMatchObject({ status: 'ended', suspension_reason: null })
      expect(ended.ended_at).not.toBeNull()
      expect(await write(tenant, 'billing_source', { status: 'active' })).toBe(false)
    })
  })

  it('reads the seam: the newest release of a source, whatever its state, and the applied revision', async () => {
    const tenant = await seedTenant(pool, 'billing_source')
    expect(await newestRelease(pool, tenant, 'billing_source')).toBeUndefined()
    expect(await appliedRevision(pool, tenant)).toBeNull()
    const first = release(tenant, 'billing_source'), second = release(tenant, 'billing_source')
    await transaction(pool, async client => { await insertRelease(client, first); await insertRelease(client, second) })
    expect((await newestRelease(pool, tenant, 'billing_source'))!.id).toBe(second.id)
    expect(await revokeUnapplied(pool, tenant, 'billing_source')).toHaveLength(2)
    expect((await newestRelease(pool, tenant, 'billing_source'))).toMatchObject({ id: second.id, authorized: false })
    await markApplied(pool, first.id)
    expect(await appliedRevision(pool, tenant)).toBe(first.revisionId)
  })

  describe('the delivery engine around a source', () => {
    const jobOf = (tenant: string, r: { id: string; revisionId: string }, extra: Partial<SharedReconfigureJob> = {}) =>
      ({ controlTenantId: tenant, authority: { order_id: r.id, target_revision_id: r.revisionId, entitlement, branches: { apply: [], archive: [] } }, ...extra }) as unknown as SharedReconfigureJob
    const authorize = (job: SharedReconfigureJob) => transaction(pool, client => assertReleaseAuthority(client, job))
    /** A workspace billing created, handed to billing_source, with a release of the given source and a subscription bound for the sink. */
    async function handedOver(releaseSource: ReleaseSource) {
      const { id } = await billingTenant()
      const r = release(id, releaseSource)
      if (releaseSource === 'billing') await insertRelease(pool, r)
      await switchTo(id, 'billing_source')
      if (releaseSource === 'billing_source') await insertRelease(pool, r)
      await seedSubscription(pool, { id: Math.floor(Math.random() * 1e12) + 1, tenantId: id })
      return { tenant: id, release: r }
    }

    it('refuses a delivery, a restore included, whose release comes from another source than the tenant\'s', async () => {
      const old = await handedOver('billing')
      await expect(authorize(jobOf(old.tenant, old.release))).rejects.toThrow('order_not_released')
      await expect(authorize(jobOf(old.tenant, old.release, { restore: true } as Partial<SharedReconfigureJob>))).rejects.toThrow('order_not_released')
      const own = await handedOver('billing_source')
      await authorize(jobOf(own.tenant, own.release))
    })

    it('does not close the jobs of another source\'s release as stale, and still closes billing\'s own', async () => {
      const own = await handedOver('billing_source')
      const queue = (tenant: string, orderId: string, revision: string) => pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason)
        VALUES($1,$2,$4,$3,repeat('a',64),'test',1,'sweep test')`, [randomUUID(), tenant, { operation: 'reconfigure', requestId: randomUUID(), authority: { order_id: orderId, target_revision_id: revision } }, randomUUID()])
      await pool.query("INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$2,$2,true,1)", [own.tenant, `s${own.tenant.replaceAll('-', '').slice(0, 20)}`, `${own.tenant}.example.test`])
      await queue(own.tenant, own.release.id, own.release.revisionId)
      await queue(own.tenant, randomUUID(), randomUUID())
      await recoverCommercialSystemJobs(pool)
      const states = (await pool.query("SELECT payload#>>'{authority,order_id}' AS order_id,state FROM shared_jobs WHERE control_tenant_id=$1", [own.tenant])).rows
      expect(states.find(j => j.order_id === own.release.id).state).toBe('queued')
      expect(states.find(j => j.order_id !== own.release.id).state).toBe('failed')
    })

    it('refuses to rebuild a restored workspace from an applied release of the previous source', async () => {
      const own = await handedOver('billing')
      const slug = `r${own.tenant.replaceAll('-', '').slice(0, 20)}`
      await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$2,$2,true,1)', [own.tenant, slug, `${slug}.example.test`])
      await markApplied(pool, own.release.id)
      // The source switch keeps the old applied release as history; it cannot authorize a restore.
      expect(await reconcileAfterRestore(pool, { tenant_id: own.tenant, runner: fakeObserveRunner({ commercial_revision_id: own.release.revisionId, commercial_digest: entitlement.digest, status: 'active', commercial_valid_until: null, branches: [] }) })).toEqual({ ready: false, reason: 'commercial_reconcile_failed' })
    })

    describe('restore from the applied entitlement seam', () => {
      const observation = (revision: string | null, over: object = {}) => fakeObserveRunner({ commercial_revision_id: revision, commercial_digest: entitlement.digest, status: 'active', commercial_valid_until: null, branches: [], ...over })
      async function appliedTenant(source: TenantSource) {
        const tenant = await seedTenant(pool, source)
        const applied = release(tenant, source)
        await insertRelease(pool, applied)
        await markApplied(pool, applied.id)
        if (source === 'billing_source') await seedSubscription(pool, { id: Math.floor(Math.random() * 1e12) + 1, tenantId: tenant })
        return { tenant, applied }
      }
      async function appliedBillingTenant() {
        const { id: tenant, subscription } = await billingTenant()
        const applied = release(tenant, 'billing')
        const customer = (await pool.query('SELECT customer_id FROM subscriptions WHERE id=$1', [subscription])).rows[0].customer_id
        const slug = `b${tenant.replaceAll('-', '').slice(0, 20)}`
        await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$2,$2,true,1)', [tenant, slug, `${slug}.example.test`])
        await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [applied.revisionId, subscription, { customer_id: customer, entitlement }, randomUUID()])
        await pool.query('UPDATE subscriptions SET applied_revision_id=$2,revision=revision+1 WHERE id=$1', [subscription, applied.revisionId])
        await pool.query("INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'new',$4,$5,'paid','applied',$6,'restore fixture',0,'SAR',2)", [applied.id, customer, subscription, randomUUID(), applied.revisionId, randomUUID()])
        return { tenant, applied }
      }
      it('preserves billing readiness and repair from its valid applied seam release', async () => {
        const { tenant, applied } = await appliedBillingTenant()
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId) })).toEqual({ ready: true })
        const result = await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(randomUUID()) })
        expect(result.ready).toBe(false)
        const job = (await pool.query('SELECT payload FROM shared_jobs WHERE id=$1', [result.job_id])).rows[0].payload
        expect(job.authority.order_id).toBe(applied.id)
        expect(job.authority).not.toHaveProperty('accept_application_excess')
        await authorize(job)
      })
      it('refuses billing readiness when its applied seam reference is lost', async () => {
        const { tenant, applied } = await appliedBillingTenant()
        await pool.query('UPDATE entitlement_state SET applied_release_id=NULL WHERE control_tenant_id=$1', [tenant])
        expect((await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId) })).ready).toBe(false)
      })
      it.each(['billing_source', 'manual'] as const)('accepts a matching %s workspace without a billing subscription', async source => {
        const { tenant, applied } = await appliedTenant(source)
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId) })).toEqual({ ready: true })
      })
      it.each([['manual', 'billing_source'], ['billing_source', 'manual']] as const)('refuses the applied release after %s hands over to %s', async (from, to) => {
        const { tenant, applied } = await appliedTenant(from)
        await switchTo(tenant, to)
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId) })).toEqual({ ready: false, reason: 'commercial_reconcile_failed' })
        await expect(authorize(jobOf(tenant, applied, { restore: true } as Partial<SharedReconfigureJob>))).rejects.toThrow('order_not_released')
      })
      it.each(['billing_source', 'manual'] as const)('restores applied %s authority while a real writer queues and cancels a replacement', async source => {
        const tenant = await seedTenant(pool, source)
        if (source === 'billing_source') await seedSubscription(pool, { id: Math.floor(Math.random() * 1e12) + 1, tenantId: tenant })
        const binding = (await pool.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1', [tenant])).rows[0]
        const author = async (next: boolean) => {
          if (source === 'manual') await grantPermanentEntitlement(pool, { tenantId: tenant, apps: next ? ['crm'] : [], replaces: undefined, actor: 'test', reason: 'Restore writer lifecycle', dryRun: false })
          else await transaction(pool, client => authorRelease(client, { tenantId: tenant, binding, entitlement: { ...entitlement, digest: (next ? '2' : '1').repeat(64) } }))
        }
        await author(false)
        const applied = (await pool.query('SELECT * FROM entitlement_releases WHERE control_tenant_id=$1', [tenant])).rows[0]
        const [ordinary] = (await pool.query("SELECT payload->'authority' AS authority FROM shared_jobs WHERE control_tenant_id=$1", [tenant])).rows
        expect(ordinary.authority.accept_application_excess).toBe(source === 'billing_source' ? true : undefined)
        await markApplied(pool, applied.id)
        await pool.query("UPDATE shared_jobs SET state='verified' WHERE control_tenant_id=$1", [tenant])
        await author(true)
        expect((await state(tenant)).coverage_revision).toBe(2)
        const observe = fakeObserveRunner({ commercial_revision_id: applied.revision_id, commercial_digest: applied.entitlement.digest, status: 'active', commercial_valid_until: null, trial_ends_at: null, branches: [] })
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observe })).toEqual({ ready: true })
        await transaction(pool, async client => {
          if (source === 'billing_source') await retireUnapplied(client, tenant)
          else { await revokeUnapplied(client, tenant, source); await client.query("UPDATE shared_jobs SET state='failed' WHERE control_tenant_id=$1 AND state='queued'", [tenant]) }
        })
        expect((await state(tenant)).coverage_revision).toBe(2)
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observe })).toEqual({ ready: true })
        const repair = await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(randomUUID()) })
        expect(repair.job_id).toBeDefined()
        expect((await pool.query('SELECT payload FROM shared_jobs WHERE id=$1', [repair.job_id])).rows[0].payload.authority.order_id).toBe(applied.id)
      })
      it.each(['billing_source', 'manual'] as const)('repairs an older %s backup from the applied release, ignoring a pending release', async source => {
        const { tenant, applied } = await appliedTenant(source)
        await insertRelease(pool, release(tenant, source))
        const previous = randomUUID()
        const result = await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(previous) })
        expect(result.ready).toBe(false)
        expect(result.job_id).toBeDefined()
        const job = (await pool.query('SELECT payload FROM shared_jobs WHERE id=$1', [result.job_id])).rows[0].payload as SharedReconfigureJob
        expect(job.authority).toMatchObject({ order_id: applied.id, previous_revision_id: previous, target_revision_id: applied.revisionId, entitlement, excess_settle: true })
        expect(job.authority.accept_application_excess).toBe(source === 'billing_source' ? true : undefined)
        await authorize(job)
      })
      it.each(['billing_source', 'manual'] as const)('keeps an ended %s workspace isolated even if its revision matches', async source => {
        const { tenant, applied } = await appliedTenant(source)
        await transaction(pool, client => writeSourceStatus(client, source, tenant, { status: 'ended' }))
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId) })).toEqual({ ready: false, reason: 'tenant_ended' })
      })
      it('requires the manual suspension to match the restored lifecycle', async () => {
        const { tenant, applied } = await appliedTenant('manual')
        await as('manual', "UPDATE entitlement_state SET status='suspended',suspension_reason='vendor' WHERE control_tenant_id=$1", [tenant])
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId) })).toEqual({ ready: false, reason: 'commercial_lifecycle_mismatch' })
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId, { status: 'suspended', suspension_reason: 'vendor' }) })).toEqual({ ready: true })
      })
      it.each(['vendor', 'non_payment'] as const)('requires the exact restored suspension reason %s', async reason => {
        const { tenant, applied } = await appliedTenant('manual')
        await as('manual', "UPDATE entitlement_state SET status='suspended',suspension_reason=$2 WHERE control_tenant_id=$1", [tenant, reason])
        for (const wrong of [undefined, null, reason === 'vendor' ? 'non_payment' : 'vendor']) {
          expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId, { status: 'suspended', suspension_reason: wrong }) })).toEqual({ ready: false, reason: 'commercial_lifecycle_mismatch' })
        }
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId, { status: 'suspended', suspension_reason: reason }) })).toEqual({ ready: true })
      })
      it('refuses missing applied truth and a tenant with no explicit source', async () => {
        for (const source of ['billing_source', 'manual', 'billing'] as const) {
          const tenant = await seedTenant(pool, source)
          if (source === 'billing') await pool.query('DELETE FROM entitlement_state WHERE control_tenant_id=$1', [tenant])
          expect((await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(null) })).ready).toBe(false)
          expect((await pool.query('SELECT 1 FROM shared_jobs WHERE control_tenant_id=$1', [tenant])).rowCount).toBe(0)
        }
      })
      it('refuses an applied reference belonging to another tenant', async () => {
        const own = await appliedTenant('manual'), other = await appliedTenant('manual')
        await pool.query('UPDATE entitlement_state SET applied_release_id=$2 WHERE control_tenant_id=$1', [own.tenant, other.applied.id])
        expect((await reconcileAfterRestore(pool, { tenant_id: own.tenant, runner: observation(other.applied.revisionId) })).ready).toBe(false)
      })
      it('uses the applied source lifecycle job and never an older billing invoice', async () => {
        const { tenant, applied } = await appliedTenant('manual')
        await pool.query('UPDATE entitlement_state SET coverage_revision=2 WHERE control_tenant_id=$1', [tenant])
        const addPolicy = (orderId: string, expiry: string | null, coverage: number) => pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state)
          VALUES($1::uuid,$2,$1::text,$3,repeat('a',64),'test',1,'restore lifecycle fixture','verified')`, [randomUUID(), tenant,
          { operation: 'reconfigure', requestId: randomUUID(), authority: { order_id: orderId, target_revision_id: applied.revisionId, commercial_valid_until: expiry, commercial_valid_until_revision: coverage, trial_ends_at: null } }])
        await addPolicy(randomUUID(), '2025-01-01', 2)
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId) })).toEqual({ ready: false, reason: 'commercial_lifecycle_authority_unavailable' })
        await addPolicy(applied.id, null, 1)
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId, { trial_ends_at: null }) })).toEqual({ ready: true })
        // These permanent rows also reach the staff operation feed after this restore finishes.
        const feed = await allOperations(pool, tenant, 1, null)
        expect(feed.total).toBe(2)
        expect(feed.items.map(row => platformOperationSchema.parse(operationItem(row)))).toHaveLength(2)
      })
      it('replaces a restored trial policy with the source policy even when the revision matches', async () => {
        const { tenant, applied } = await appliedTenant('manual')
        const result = await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId, { trial_ends_at: '2099-01-01T00:00:00.000Z', post_trial_digest: '1'.repeat(64) }) })
        expect(result.ready).toBe(false)
        const job = (await pool.query('SELECT payload FROM shared_jobs WHERE id=$1', [result.job_id])).rows[0].payload
        expect(job.authority.trial_ends_at).toBeNull()
      })
      it('compares and repairs AI values from the live ledger instead of the backup', async () => {
        const { tenant, applied } = await appliedTenant('manual')
        await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Restore ledger',$2)", [randomUUID(), tenant])
        await pool.query('UPDATE ai_billing_settings SET trial_allowance_minor=500,monthly_allowance_minor=0,usd_rate=3.75 WHERE singleton')
        const result = await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId, { features: { 'ai.balance.granted': 999999, 'ai.allowance.trial': 0, 'ai.allowance.monthly': 0 } }) })
        expect(result.ready).toBe(false)
        const job = (await pool.query('SELECT payload FROM shared_jobs WHERE id=$1', [result.job_id])).rows[0].payload
        expect(job.authority.entitlement.features).toMatchObject({ 'ai.balance.granted': 0, 'ai.allowance.trial': 133333, 'ai.allowance.monthly': 0 })
      })
      it.each(['billing_source', 'manual'] as const)('keeps an applied %s restore repair valid after authorization is revoked, but refuses an unapplied release', async source => {
        const { tenant, applied } = await appliedTenant(source)
        const pending = release(tenant, source)
        await insertRelease(pool, pending)
        await pool.query('UPDATE entitlement_releases SET authorized=false WHERE control_tenant_id=$1', [tenant])
        const restore = { restore: true } as Partial<SharedReconfigureJob>
        await authorize(jobOf(tenant, applied, restore))
        const changedFeatures = structuredClone(jobOf(tenant, applied, restore))
        changedFeatures.authority.entitlement.features['users.limit'] = 99
        await expect(authorize(changedFeatures)).rejects.toThrow('order_not_released')
        const changedModules = structuredClone(jobOf(tenant, applied, restore))
        changedModules.authority.entitlement.modules = ['liwan_core', 'liwan_crm']
        await expect(authorize(changedModules)).rejects.toThrow('order_not_released')
        await expect(authorize(jobOf(tenant, pending, restore))).rejects.toThrow('order_not_released')
      })
      it('refuses an applied billing_source restore without its source owner', async () => {
        const tenant = await seedTenant(pool, 'billing_source')
        const applied = release(tenant, 'billing_source')
        await insertRelease(pool, applied)
        await markApplied(pool, applied.id)
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId) })).toEqual({ ready: false, reason: 'commercial_reconcile_failed' })
        await expect(authorize(jobOf(tenant, applied, { restore: true } as Partial<SharedReconfigureJob>))).rejects.toThrow('order_not_released')
      })
      it.each(['source', 'applied release'] as const)('refuses a %s changed during observation', async field => {
        const { tenant, applied } = await appliedTenant('manual')
        const runner = async () => {
          if (field === 'source') await switchTo(tenant, 'billing_source')
          else { const changed = release(tenant, 'manual'); await insertRelease(pool, changed); await markApplied(pool, changed.id) }
          return observation(applied.revisionId)({ tenant_id: tenant, database: 'unused' })
        }
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner })).toEqual({ ready: false, reason: 'commercial_authority_changed' })
        expect((await pool.query('SELECT 1 FROM shared_jobs WHERE control_tenant_id=$1', [tenant])).rowCount).toBe(0)
      })
      it('refuses a lifecycle authority missing at the current coverage fence', async () => {
        const { tenant, applied } = await appliedTenant('manual')
        await pool.query('UPDATE entitlement_state SET coverage_revision=1 WHERE control_tenant_id=$1', [tenant])
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner: observation(applied.revisionId) })).toEqual({ ready: false, reason: 'commercial_lifecycle_authority_unavailable' })
      })
      it('refuses an authority that changed during observation', async () => {
        const { tenant, applied } = await appliedTenant('manual')
        const runner = async () => {
          await as('manual', "UPDATE entitlement_state SET status='suspended',suspension_reason='vendor' WHERE control_tenant_id=$1", [tenant])
          return observation(applied.revisionId)({ tenant_id: tenant, database: 'unused' })
        }
        expect(await reconcileAfterRestore(pool, { tenant_id: tenant, runner })).toEqual({ ready: false, reason: 'commercial_authority_changed' })
      })
    })
  })
})
