import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { seedSubscription } from '../billing-source/__tests__/source-support.js'
import { seedTenant } from '../billing-source/__tests__/support.js'
import { transaction } from '../db.js'
import { declareWriter } from '../entitlements/source.js'
import { PENDING_STATUS_SQL, recordStatusPushed, writeSourceStatus } from '../entitlements/lifecycle.js'
import { setVendorSuspension } from '../entitlements/operator-status.js'
import { assertReleaseAuthority } from '../entitlements/authority.js'
import { grantPermanentEntitlement, type ManualGrantInput } from '../entitlements/manual.js'
import { manualReleaseSink } from '../entitlements/manual-sink.js'
import { releaseSink, releaseSinks } from '../entitlements/providers.js'
import { runSubscriptionReconfigure } from '../shared/subscription-reconfigure.js'
import type { Config } from '../config.js'
import { createCommercialScheduler } from '../commercial/scheduler.js'
import { generateRenewals } from '../commercial/renewals.js'
import { expireTrials } from '../commercial/trial-expiry.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { acceptQuote } from '../commercial/orders.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { pushCatalogEntitlement } from '../commercial/catalog-entitlements.js'
import { latestPublishedRelease } from '../commercial/catalog-releases.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { client, money, monthly, setup, url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
const ALL_SELLABLE = ['appointments', 'crm', 'finance', 'inbox', 'integrations', 'payments', 'people', 'projects']

suite('manual permanent entitlement grant (requires CONTROL_TEST_DATABASE_URL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => {
    const { version } = await setup(pool)
    expect((await client(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Manual grant tests' })).status).toBe(201)
  })
  afterAll(async () => { await pool.end() })

  const grant = (tenantId: string, over: Partial<ManualGrantInput> = {}) =>
    grantPermanentEntitlement(pool, { tenantId, apps: 'all', replaces: undefined, actor: 'cli:alice', reason: 'internal workspace', dryRun: false, ...over })
  const releases = async (tenantId: string) => (await pool.query("SELECT * FROM entitlement_releases WHERE control_tenant_id=$1 AND source='manual' ORDER BY created_at,id", [tenantId])).rows
  const jobs = async (tenantId: string) => (await pool.query("SELECT id,state,payload FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure' ORDER BY created_at,id", [tenantId])).rows
  const audits = async (tenantId: string) => (await pool.query("SELECT actor,reason,metadata FROM audit_events WHERE subject=$1 AND action='entitlement.manual_granted'", [tenantId])).rows
  const source = async (tenantId: string) => (await pool.query('SELECT source,status,coverage_revision,applied_release_id FROM entitlement_state WHERE control_tenant_id=$1', [tenantId])).rows[0]
  const switches = async (tenantId: string) => (await pool.query('SELECT from_source,to_source,actor,reason FROM entitlement_source_switches WHERE control_tenant_id=$1', [tenantId])).rows
  /** Everything a grant could write for the tenant, to prove a refusal or a dry run wrote nothing. */
  const written = async (tenantId: string) => JSON.stringify([await releases(tenantId), await jobs(tenantId), await audits(tenantId), await source(tenantId), await switches(tenantId),
    (await pool.query('SELECT renewal_at,revision FROM subscriptions WHERE tenant_id=$1', [tenantId])).rows])
  const runner = async ({ job }: { job: SharedReconfigureJob }) => ({
    order_id: job.authority.order_id, tenant_id: job.binding.database, database: job.binding.database, target_revision_id: job.authority.target_revision_id,
    observed_entitlement_digest: job.authority.entitlement.digest, observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [], root_company_id: 1,
  } as never)
  const deliver = async (tenantId: string) => runSubscriptionReconfigure(pool, (await jobs(tenantId)).at(-1)!.id, runner)

  /** A workspace billing feeds: a settled active subscription whose renewal is due, and billing's own state row from its trigger. */
  async function billingTenant(state = 'active') {
    const tenantId = randomUUID(), customer = randomUUID(), subscription = randomUUID(), slug = `t${tenantId.replaceAll('-', '').slice(0, 20)}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Billing fed','saas','shared_managed',$2,true)", [tenantId, `manual-${tenantId}`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$2,$2,true,1)', [tenantId, slug, `${slug}.example.test`])
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Billing fed customer',$2)", [customer, tenantId])
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state,renewal_at) VALUES($1,$2,$3,$4,'2026-01-01')", [subscription, customer, tenantId, state])
    return { tenantId, customer, subscription }
  }

  it('grants every application with no end: a manual release, one queued job with no expiry fields, one audit row', async () => {
    const tenant = await seedTenant(pool, 'manual')
    const result = await grant(tenant)
    expect(result).toMatchObject({ outcome: 'granted', apps: ALL_SELLABLE, replaced: null })
    const [release] = await releases(tenant)
    expect(release).toMatchObject({ source: 'manual', authorized: true, applied_at: null })
    expect(release.entitlement.digest).toBe(result.digest)
    expect(release.entitlement.features).toMatchObject({ 'crm.enabled': true, 'hr.enabled': true, 'users.limit': 100, 'storage.limit_mb': 1_000_000_000, 'branches.extra_limit': null })
    const [job] = await jobs(tenant)
    expect(await jobs(tenant)).toHaveLength(1)
    expect(job.state).toBe('queued')
    expect(job.payload.authority).toMatchObject({ order_id: release.id, target_revision_id: release.revision_id, previous_revision_id: null, trial_ends_at: null, commercial_valid_until: null })
    for (const key of ['post_trial_features', 'post_trial_modules', 'post_trial_digest', 'excess_settle', 'accept_application_excess', 'ai_push']) expect(job.payload.authority).not.toHaveProperty(key)
    expect(await audits(tenant)).toEqual([{ actor: 'cli:alice', reason: 'internal workspace', metadata: { apps: ALL_SELLABLE, digest: result.digest, replaced: null, release_id: release.id } }])
    expect(Number((await source(tenant)).coverage_revision)).toBe(1)
  })

  it('grants only the named applications and closes the others', async () => {
    const tenant = await seedTenant(pool, 'manual')
    expect(await grant(tenant, { apps: ['crm', 'people', 'crm'] })).toMatchObject({ outcome: 'granted', apps: ['crm', 'people'] })
    expect((await releases(tenant))[0].entitlement.features).toMatchObject({ 'crm.enabled': true, 'hr.enabled': true, 'pmo.enabled': false, 'finance.enabled': false })
  })

  it('refuses an unknown application id and lists the valid ones, writing nothing', async () => {
    const tenant = await seedTenant(pool, 'manual')
    const before = await written(tenant)
    await expect(grant(tenant, { apps: ['crm', 'nonsense'] })).rejects.toThrow(`unknown application id nonsense; valid ids: ${ALL_SELLABLE.join(', ')}`)
    expect(await written(tenant)).toBe(before)
  })

  it('refuses a tenant that billing or the billing source feeds unless --replaces names that exact source', async () => {
    const billing = await billingTenant()
    const before = await written(billing.tenantId)
    await expect(grant(billing.tenantId)).rejects.toThrow('the tenant is fed by billing; pass --replaces billing to replace it')
    await expect(grant(billing.tenantId, { replaces: 'billing_source' })).rejects.toThrow('the tenant is fed by billing; pass --replaces billing to replace it (got --replaces billing_source)')
    expect(await written(billing.tenantId)).toBe(before)
    const own = await seedTenant(pool, 'billing_source')
    await expect(grant(own)).rejects.toThrow('the tenant is fed by billing_source; pass --replaces billing_source')
    await expect(grant(own, { replaces: 'billing' })).rejects.toThrow('(got --replaces billing)')
    const manual = await seedTenant(pool, 'manual')
    await expect(grant(manual, { replaces: 'billing' })).rejects.toThrow('--replaces billing given, but the tenant is already fed by manual')
    expect(await releases(own)).toHaveLength(0)
  })

  it('replaces billing with the right word: parks its renewal, records the switch, audits once, and the release is manual', async () => {
    const t = await billingTenant()
    const result = await grant(t.tenantId, { replaces: 'billing' })
    expect(result).toMatchObject({ outcome: 'granted', replaced: 'billing' })
    expect((await source(t.tenantId)).source).toBe('manual')
    expect((await pool.query('SELECT renewal_at FROM subscriptions WHERE id=$1', [t.subscription])).rows[0].renewal_at).toBeNull()
    expect(await switches(t.tenantId)).toEqual([{ from_source: 'billing', to_source: 'manual', actor: 'cli:alice', reason: 'internal workspace' }])
    expect(await audits(t.tenantId)).toHaveLength(1)
    expect(await releases(t.tenantId)).toHaveLength(1)
  })

  it('replaces the billing source the same way, leaving its subscription row alone', async () => {
    const tenant = await seedTenant(pool, 'billing_source')
    await seedSubscription(pool, { id: Math.floor(Math.random() * 1e12) + 1, tenantId: tenant })
    expect(await grant(tenant, { replaces: 'billing_source' })).toMatchObject({ outcome: 'granted', replaced: 'billing_source' })
    expect(await switches(tenant)).toMatchObject([{ from_source: 'billing_source', to_source: 'manual' }])
    expect((await pool.query('SELECT control_tenant_id FROM billing_source_subscriptions WHERE control_tenant_id=$1', [tenant])).rowCount).toBe(1)
  })

  it('replacing the billing source lifts its non-payment read-only state: active again, the push queued, the lift in the audit row', async () => {
    const tenant = await seedTenant(pool, 'billing_source')
    await transaction(pool, async c => { await writeSourceStatus(c, 'billing_source', tenant, { status: 'suspended', reason: 'non_payment' }); await recordStatusPushed(c, tenant, 'suspended', 'non_payment') })
    expect(await grant(tenant, { replaces: 'billing_source' })).toMatchObject({ outcome: 'granted', replaced: 'billing_source' })
    expect(await source(tenant)).toMatchObject({ source: 'manual', status: 'active' })
    expect((await pool.query('SELECT suspension_reason FROM entitlement_state WHERE control_tenant_id=$1', [tenant])).rows[0].suspension_reason).toBeNull()
    expect((await pool.query(PENDING_STATUS_SQL)).rows).toContainEqual({ tenant_id: tenant, wanted: 'active' })
    expect((await audits(tenant))[0].metadata).toMatchObject({ replaced: 'billing_source', lifted_non_payment: true })
  })

  it('a vendor suspension survives the replacement and is lifted only by resume', async () => {
    const tenant = await seedTenant(pool, 'billing_source')
    await transaction(pool, async c => { await declareWriter(c, 'operator'); await setVendorSuspension(c, tenant, true) })
    await grant(tenant, { replaces: 'billing_source' })
    expect((await pool.query('SELECT status,suspension_reason FROM entitlement_state WHERE control_tenant_id=$1', [tenant])).rows[0]).toEqual({ status: 'suspended', suspension_reason: 'vendor' })
    expect((await audits(tenant))[0].metadata).not.toHaveProperty('lifted_non_payment')
  })

  it('refuses to replace a billing tenant that is not settled, writing nothing', async () => {
    const pastDue = await billingTenant('past_due')
    const before = await written(pastDue.tenantId)
    await expect(grant(pastDue.tenantId, { replaces: 'billing' })).rejects.toThrow('the billing subscription is not settled (past_due)')
    expect(await written(pastDue.tenantId)).toBe(before)
  })

  it('refuses a busy billing tenant with the switch error unchanged and keeps billing\'s renewal', async () => {
    const t = await billingTenant()
    await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state)
      VALUES($1,$2,$3,$4,repeat('a',64),'test',1,'busy','queued')`, [randomUUID(), t.tenantId, randomUUID(), { operation: 'reconfigure', requestId: randomUUID(), authority: {} }])
    await expect(grant(t.tenantId, { replaces: 'billing' })).rejects.toThrow('entitlement_source_switch_busy')
    await expect(grant(t.tenantId, { replaces: 'billing', dryRun: true })).rejects.toThrow('entitlement_source_switch_busy')
    expect((await source(t.tenantId)).source).toBe('billing')
    expect((await pool.query('SELECT renewal_at FROM subscriptions WHERE id=$1', [t.subscription])).rows[0].renewal_at).not.toBeNull()
    expect(await audits(t.tenantId)).toHaveLength(0)
  })

  it('refuses an unknown tenant, a tenant never provisioned, an ended tenant, a tenant without a binding and a deleting workspace', async () => {
    await expect(grant(randomUUID())).rejects.toThrow('tenant not found')
    const bare = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Bare','saas','shared_managed',$2,true)", [bare, `manual-${bare}`])
    await expect(grant(bare)).rejects.toThrow('tenant has no entitlement state')
    const ended = await seedTenant(pool, 'manual')
    await transaction(pool, async c => { await c.query("SELECT set_config('liwan.entitlement_writer','manual',true)"); await c.query("UPDATE entitlement_state SET status='ended',ended_at=now() WHERE control_tenant_id=$1", [ended]) })
    await expect(grant(ended)).rejects.toThrow('the tenant has ended')
    const unbound = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Unbound','saas','shared_managed',$2,true)", [unbound, `manual-${unbound}`])
    await transaction(pool, async c => { await declareWriter(c, 'manual'); await c.query("INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,'manual')", [unbound]) })
    await expect(grant(unbound)).rejects.toThrow('no enabled workspace binding')
    const deleting = await seedTenant(pool, 'manual')
    const customer = randomUUID()
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Deleting',$2)", [customer, deleting])
    await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
      VALUES($1,$2,'deleting',now(),'t',now(),'t',now(),now(),now(),now(),'{}'::jsonb,$3,'not_cancellable','no_subscription')`, [randomUUID(), customer, 'a'.repeat(64)])
    await expect(grant(deleting)).rejects.toThrow('open deletion request')
    for (const tenant of [ended, unbound, deleting]) expect(await releases(tenant)).toHaveLength(0)
  })

  it('--dry-run checks everything and writes nothing, for a manual tenant and for a replacement', async () => {
    const manual = await seedTenant(pool, 'manual')
    const billing = await billingTenant()
    const [manualBefore, billingBefore] = [await written(manual), await written(billing.tenantId)]
    expect(await grant(manual, { dryRun: true })).toMatchObject({ outcome: 'would_grant', replaced: null })
    expect(await grant(billing.tenantId, { dryRun: true, replaces: 'billing' })).toMatchObject({ outcome: 'would_grant', replaced: 'billing' })
    await expect(grant(billing.tenantId, { dryRun: true })).rejects.toThrow('pass --replaces billing')
    await expect(grant(manual, { dryRun: true, apps: ['nonsense'] })).rejects.toThrow('unknown application id')
    expect(await written(manual)).toBe(manualBefore)
    expect(await written(billing.tenantId)).toBe(billingBefore)
  })

  it('is safe to run twice: queued, then applied, writing no second release, job or audit row', async () => {
    const tenant = await seedTenant(pool, 'manual')
    const first = await grant(tenant)
    expect(await grant(tenant)).toEqual({ outcome: 'already_queued', digest: first.digest })
    expect(await deliver(tenant)).toMatchObject({ state: 'verified' })
    expect(await grant(tenant)).toEqual({ outcome: 'already_granted', digest: first.digest })
    expect(await releases(tenant)).toHaveLength(1)
    expect(await jobs(tenant)).toHaveLength(1)
    expect(await audits(tenant)).toHaveLength(1)
  })

  it('the sink applies the release: the job verifies, the release becomes the applied one, and a changed grant is a new revision', async () => {
    const tenant = await seedTenant(pool, 'manual')
    await grant(tenant, { apps: ['crm'] })
    expect(await deliver(tenant)).toMatchObject({ state: 'verified' })
    const [first] = await releases(tenant)
    expect(first.applied_at).not.toBeNull()
    expect((await source(tenant)).applied_release_id).toBe(first.id)
    // The next grant waits behind nothing, supersedes nothing that was applied, and carries the applied revision as its predecessor.
    expect(await grant(tenant, { apps: ['crm', 'people'] })).toMatchObject({ outcome: 'granted' })
    const rows = await releases(tenant)
    expect(rows).toHaveLength(2)
    expect(rows[0].authorized).toBe(true)
    expect((await jobs(tenant)).at(-1)!.payload.authority).toMatchObject({ previous_revision_id: first.revision_id, target_revision_id: rows[1].revision_id })
    expect(await deliver(tenant)).toMatchObject({ state: 'verified' })
    expect((await source(tenant)).applied_release_id).toBe(rows[1].id)
  })

  describe('a grant repeated on another catalog release', () => {
    const newestSolution = async () => (await pool.query('SELECT e.solution FROM catalog_releases r JOIN catalog_entries e ON e.version=r.catalog_version ORDER BY r.created_at DESC,r.id LIMIT 1')).rows[0].solution
    /** Publishes the solution as a release of its own, with a version and an id of its own: the newest one from now on. */
    async function publishRelease(solution: unknown) {
      const version = `manual-${randomUUID()}`
      await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published',$3,$4)", [randomUUID(), version, solution, randomUUID().replaceAll('-', '').repeat(2)])
      expect((await client(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Another release' })).status).toBe(201)
    }

    it('is already queued, then already granted, when only the id of the release and so the digest differ', async () => {
      const tenant = await seedTenant(pool, 'manual')
      const first = await grant(tenant, { apps: ['crm'] })
      await publishRelease(await newestSolution())
      expect((await grant(await seedTenant(pool, 'manual'), { apps: ['crm'], dryRun: true })).digest).not.toBe(first.digest)
      expect(await grant(tenant, { apps: ['crm'] })).toEqual({ outcome: 'already_queued', digest: first.digest })
      expect(await deliver(tenant)).toMatchObject({ state: 'verified' })
      expect(await grant(tenant, { apps: ['crm'] })).toEqual({ outcome: 'already_granted', digest: first.digest })
      expect(await releases(tenant)).toHaveLength(1)
      expect(await jobs(tenant)).toHaveLength(1)
      expect(await audits(tenant)).toHaveLength(1)
      expect(await grant(tenant, { apps: ['crm', 'people'] })).toMatchObject({ outcome: 'granted' })
    })

    it.each<[string, (solution: any) => void]>([
      ['feature', solution => { solution.tiers.find((tier: any) => tier.id === 'crm').features.push('boolean:crm.fixture_extra') }],
      ['limit', solution => { solution.tiers.find((tier: any) => tier.id === 'crm').features.push('limit:crm.fixture_limit:7') }],
      ['module', solution => { solution.base_modules.push('liwan_fixture_extra') }],
    ])('is another grant, queued or applied, when the release has one more %s', async (_name, edit) => {
      const tenant = await seedTenant(pool, 'manual')
      await grant(tenant, { apps: ['crm'] })
      const solution = await newestSolution(), edited = structuredClone(solution)
      edit(edited)
      await publishRelease(edited)
      try {
        await expect(grant(tenant, { apps: ['crm'] })).rejects.toThrow('a delivery to this tenant is queued')
        expect(await deliver(tenant)).toMatchObject({ state: 'verified' })
        expect(await grant(tenant, { apps: ['crm'] })).toMatchObject({ outcome: 'granted' })
        expect(await releases(tenant)).toHaveLength(2)
      } finally { await publishRelease(solution) }
    })
  })

  it('refuses a changed grant while the previous delivery is in flight', async () => {
    const tenant = await seedTenant(pool, 'manual')
    await grant(tenant, { apps: ['crm'] })
    await expect(grant(tenant, { apps: ['people'] })).rejects.toThrow('a delivery to this tenant is queued; wait for its worker; a quarantined ordinary manual grant can be retried with entitlement-reconfigure-retry')
    expect(await releases(tenant)).toHaveLength(1)
  })

  it('re-granting the applied grant while another grant is queued is the in-flight refusal, not already granted', async () => {
    const tenant = await seedTenant(pool, 'manual')
    await grant(tenant, { apps: ['crm'] })
    await deliver(tenant)
    await grant(tenant, { apps: ['crm', 'people'] })
    await expect(grant(tenant, { apps: ['crm'] })).rejects.toThrow('a delivery to this tenant is queued; wait for its worker')
    expect(await releases(tenant)).toHaveLength(2)
    expect(await jobs(tenant)).toHaveLength(2)
  })

  it('re-granting the applied grant after the other grant\'s delivery failed revokes that grant and queues a new release', async () => {
    const tenant = await seedTenant(pool, 'manual')
    const first = await grant(tenant, { apps: ['crm'] })
    await deliver(tenant)
    await grant(tenant, { apps: ['crm', 'people'] })
    await pool.query("UPDATE shared_jobs SET state='failed' WHERE id=$1", [(await jobs(tenant)).at(-1)!.id])
    expect(await grant(tenant, { apps: ['crm'] })).toEqual({ outcome: 'granted', digest: first.digest, apps: ['crm'], replaced: null, endedTrial: null, stoppedRenewal: false, stoppedAutoRenew: false, liftedNonPayment: false })
    const rows = await releases(tenant)
    expect(rows.map(r => r.authorized)).toEqual([true, false, true])
    expect(rows[2].applied_at).toBeNull()
    expect((await jobs(tenant)).at(-1)).toMatchObject({ state: 'queued', payload: { authority: { order_id: rows[2].id } } })
    expect(await deliver(tenant)).toMatchObject({ state: 'verified' })
    expect(await grant(tenant, { apps: ['crm'] })).toEqual({ outcome: 'already_granted', digest: first.digest })
  })

  describe('the manual sink', () => {
    const jobOf = (tenant: string, r: { id: string; revision_id: string }) =>
      ({ controlTenantId: tenant, authority: { order_id: r.id, target_revision_id: r.revision_id, entitlement: { digest: 'x' }, branches: { apply: [], archive: [] } } }) as unknown as SharedReconfigureJob

    it('is the sink of the manual source and runs with the others', () => {
      expect(releaseSink('manual')).toBe(manualReleaseSink)
      expect(releaseSinks()).toContain(manualReleaseSink)
    })

    it('verifies only the newest authorized manual release of a tenant that the team feeds', async () => {
      const tenant = await seedTenant(pool, 'manual')
      await grant(tenant, { apps: ['crm'] })
      const [old] = await releases(tenant)
      await deliver(tenant)
      await grant(tenant, { apps: ['people'] })
      const [, current] = await releases(tenant)
      const verify = (r: typeof old) => transaction(pool, c => manualReleaseSink.verifyTarget(c, jobOf(tenant, r)))
      await verify(current)
      await expect(verify(old)).rejects.toThrow('stale_target')
      const other = await seedTenant(pool, 'billing_source')
      await expect(transaction(pool, c => manualReleaseSink.verifyTarget(c, jobOf(other, current)))).rejects.toThrow('order_not_released')
    })

    it('the engine refuses a manual release once another source feeds the tenant', async () => {
      const tenant = await seedTenant(pool, 'manual')
      await grant(tenant, { apps: ['crm'] })
      await deliver(tenant)
      const [release] = await releases(tenant)
      await transaction(pool, async c => { await c.query("SELECT set_config('liwan.entitlement_writer','switch',true)"); await c.query("UPDATE entitlement_state SET source='billing_source' WHERE control_tenant_id=$1", [tenant]) })
      await expect(transaction(pool, c => assertReleaseAuthority(c, { ...jobOf(tenant, release), authority: { ...jobOf(tenant, release).authority, entitlement: release.entitlement } } as SharedReconfigureJob))).rejects.toThrow('order_not_released')
    })

    it('puts an unstarted job of an authorized manual release back in the queue, and no other', async () => {
      const tenant = await seedTenant(pool, 'manual')
      await grant(tenant, { apps: ['crm'] })
      const [job] = await jobs(tenant)
      await pool.query("UPDATE shared_jobs SET state='needs_intervention',attempt_id=$2,journal=NULL WHERE id=$1", [job.id, randomUUID()])
      await manualReleaseSink.requeueUnstarted!(pool)
      expect((await jobs(tenant))[0].state).toBe('queued')
      await pool.query("UPDATE shared_jobs SET state='needs_intervention',journal='{\"stage\":\"started\"}'::jsonb WHERE id=$1", [job.id])
      await manualReleaseSink.requeueUnstarted!(pool)
      expect((await jobs(tenant))[0].state).toBe('needs_intervention')
      await pool.query("UPDATE shared_jobs SET state='failed' WHERE id=$1", [job.id])
    })
  })

  describe('billing\'s own rows around a replaced workspace', () => {
    const api = client(pool)
    const vendor: any = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage'] }
    const origin = 'https://liwan.test'
    const later = new Date('2027-06-01T08:00:00Z')
    let planRevision: any

    beforeAll(async () => {
      const created = await api('POST', '/plans', { name: `Manual survival ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR', prices: [{ cadence: monthly, amount: money(10000) }],
        platform_limits: {}, included_bundle_revision_ids: [], optional_bundle_revision_ids: [], included_extra_branches: 1, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }], extra_branches_limit: null,
        included_users: 1, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }],
        storage_prices: [{ cadence: monthly, amount: money(0) }], policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: 0, grace_days: 2, auto_suspend: true, auto_renew_allowed: true })
      expect(created.status).toBe(201)
      const validated = await api('POST', `/plans/${created.body.id}/validate`, { edit_revision: 1, reason: 'Manual survival' })
      const published = await api('POST', `/plans/${created.body.id}/publish`, { edit_revision: validated.body.edit_revision, reason: 'Manual survival' })
      expect(published.status).toBe(200)
      planRevision = published.body
    })

    /** A workspace billing really fed: an applied paid subscription whose renewal fell due and was invoiced; unless `settleInvoices`, that invoice is still open. */
    async function billedWorkspace({ cancelRenewal = true, settleInvoices = true } = {}) {
      const customer = randomUUID(), tenantId = randomUUID(), slug = `t${tenantId.replaceAll('-', '').slice(0, 20)}`
      await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [customer, 'Survival customer', 'Manager', `survival-${customer}@example.test`])
      const quote = await createQuoteForCustomer(pool, { customer_id: customer, request: { kind: 'new', plan_revision_id: planRevision.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: 0, requested_users: 1, requested_storage_mb: 0 } })
      const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: 0, idempotency_key: randomUUID() }, vendor)
      await pool.query("UPDATE orders SET payment_state='paid',fulfillment_state='applied' WHERE id=$1", [order.id])
      await pool.query("UPDATE invoices SET status='paid',paid_at=now() WHERE order_id=$1", [order.id])
      await pool.query("UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,state='active',renewal_at='2026-10-01',revision=revision+1 WHERE id=$1", [order.subscription_id])
      await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Survival','saas','shared_managed',$2,true)", [tenantId, `survival-${tenantId}`])
      await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$2,$2,true,1)', [tenantId, slug, `${slug}.example.test`])
      await pool.query('UPDATE customers SET tenant_id=$2 WHERE id=$1', [customer, tenantId])
      await pool.query('UPDATE subscriptions SET tenant_id=$2,revision=revision+1 WHERE id=$1', [order.subscription_id, tenantId])
      await generateRenewals(pool, { now: new Date('2026-10-02T08:00:00Z'), returnOrigin: fixedReturnOrigin(origin) })
      if (cancelRenewal) await pool.query("UPDATE orders SET cancelled=true WHERE subscription_id=$1 AND kind='renewal'", [order.subscription_id])
      expect((await pool.query("SELECT count(*)::int AS n FROM invoices WHERE subscription_id=$1 AND status='issued'", [order.subscription_id])).rows[0].n).toBe(1)
      if (cancelRenewal && settleInvoices) await pool.query("UPDATE invoices SET status='void' WHERE subscription_id=$1 AND status='issued'", [order.subscription_id])
      return { tenantId, customer, subscription: order.subscription_id as string }
    }

    /** What a periodic job could change about a tenant's entitlement or status, and billing's own rows that would feed another release. */
    const entitlementOf = async (tenantId: string) => JSON.stringify([
      (await pool.query('SELECT source,status,suspension_reason,status_pushed,applied_release_id,coverage_revision FROM entitlement_state WHERE control_tenant_id=$1', [tenantId])).rows,
      (await pool.query('SELECT id,source,authorized,applied_at FROM entitlement_releases WHERE control_tenant_id=$1 ORDER BY created_at,id', [tenantId])).rows,
      (await pool.query('SELECT id,state FROM shared_jobs WHERE control_tenant_id=$1 ORDER BY created_at,id', [tenantId])).rows,
      (await pool.query('SELECT count(*)::int AS n FROM entitlement_source_switches WHERE control_tenant_id=$1', [tenantId])).rows,
      (await pool.query(`SELECT s.state,s.revision,s.renewal_at,s.trial_ends_at,s.renewal_failure,s.billing_blocked_at,
          (SELECT count(*)::int FROM orders o WHERE o.subscription_id=s.id) AS orders,
          (SELECT count(*)::int FROM invoices i WHERE i.subscription_id=s.id) AS invoices,
          (SELECT string_agg(l.state||':'||l.attempts,',') FROM free_base_locks l WHERE l.subscription_id=s.id) AS locks
        FROM subscriptions s WHERE s.tenant_id=$1`, [tenantId])).rows,
      (await pool.query('SELECT action,subject FROM audit_events WHERE subject IN (SELECT id::text FROM subscriptions WHERE tenant_id=$1) ORDER BY created_at,id', [tenantId])).rows,
      (await pool.query('SELECT kind,status,attempts FROM commercial_outbox WHERE aggregate_id IN (SELECT id::text FROM subscriptions WHERE tenant_id=$1) ORDER BY created_at,id', [tenantId])).rows,
    ])

    async function sweepEverything(failures: string[]) {
      const scheduler = createCommercialScheduler({ pool, config: {} as Config, env: { LIWAN_COMMERCIAL_RECONCILE_EVERY: '1', LIWAN_PAYMENT_RETURN_ORIGINS: origin },
        clock: () => later.getTime(), paymentAdapter: new SimulatorAdapter(), subscriptionRunner: runner as never, tenantStatusRunner: async () => {},
        log: (message, error) => failures.push(`${message}: ${error instanceof Error ? error.message : String(error)}`) })
      vi.spyOn(console, 'debug').mockImplementation(() => {})
      const logged = vi.spyOn(console, 'error').mockImplementation((...args: unknown[]) => { failures.push(args.map(String).join(' ')) })
      try {
        await scheduler.tick()
        await scheduler.tick()
        await pushCatalogEntitlement(pool, (await latestPublishedRelease(pool))!, { now: later })
      } finally { logged.mockRestore() }
    }

    it('refuses to replace billing while a renewal order still waits for payment, writing nothing', async () => {
      const workspace = await billedWorkspace({ cancelRenewal: false })
      const before = await written(workspace.tenantId)
      await expect(grant(workspace.tenantId, { replaces: 'billing' })).rejects.toThrow('the billing subscription has an order that is not settled')
      expect(await written(workspace.tenantId)).toBe(before)
    })

    it('allows replacing billing after a partial refund was paid out: a credit-pending invoice with a refunded credit note', async () => {
      const workspace = await billedWorkspace()
      const paid = (await pool.query('SELECT id,customer_id,currency,exponent,total_minor FROM invoices WHERE subscription_id=$1 ORDER BY created_at LIMIT 1', [workspace.subscription])).rows[0]
      await pool.query("UPDATE invoices SET status='credit_pending' WHERE id=$1", [paid.id])
      await pool.query(`INSERT INTO invoice_adjustments(id,invoice_id,customer_id,kind,reason,amount_minor,currency,exponent,status,created_by,origin,cause,refund_reference,refunded_by,refunded_at)
        VALUES($1,$2,$3,'credit_note','Refund paid out',$4,$5,$6,'refunded','test','system','duplicate_payment',$7,'test',now())`, [randomUUID(), paid.id, paid.customer_id, paid.total_minor, paid.currency, paid.exponent, `re_${randomUUID()}`])
      await grant(workspace.tenantId, { replaces: 'billing' })
      expect((await source(workspace.tenantId)).source).toBe('manual')
    })

    it('refuses to replace billing while money is in flight: an open invoice, a transfer under review, a refund not paid out', async () => {
      const invoice = async (subscription: string) => (await pool.query("SELECT id,customer_id,currency,exponent,total_minor FROM invoices WHERE subscription_id=$1 ORDER BY created_at LIMIT 1", [subscription])).rows[0]
      const money = /the billing subscription has money in flight/
      const refused = async (workspace: { tenantId: string }) => {
        const before = await written(workspace.tenantId)
        await expect(grant(workspace.tenantId, { replaces: 'billing' })).rejects.toThrow(money)
        expect(await written(workspace.tenantId)).toBe(before)
      }
      await refused(await billedWorkspace({ settleInvoices: false }))

      const refund = await billedWorkspace()
      const paid = await invoice(refund.subscription)
      await pool.query("UPDATE invoices SET status='credit_pending' WHERE id=$1", [paid.id])
      await pool.query(`INSERT INTO invoice_adjustments(id,invoice_id,customer_id,kind,reason,amount_minor,currency,exponent,status,created_by,origin,cause)
        VALUES($1,$2,$3,'credit_note','Refund still to pay out',$4,$5,$6,'pending','test','system','duplicate_payment')`, [randomUUID(), paid.id, paid.customer_id, paid.total_minor, paid.currency, paid.exponent])
      await refused(refund)

      const transfer = await billedWorkspace()
      const target = await invoice(transfer.subscription), order = (await pool.query('SELECT id FROM orders WHERE subscription_id=$1 ORDER BY created_at LIMIT 1', [transfer.subscription])).rows[0].id
      const receipt = randomUUID()
      await pool.query("INSERT INTO payment_receipts(id,customer_id,invoice_id,content,media_type,size_bytes,sha256,uploaded_by) VALUES($1,$2,$3,'\\x00','application/pdf',1,repeat('a',64),'test')", [receipt, target.customer_id, target.id])
      await pool.query(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,amount_minor,currency,exponent,status,kind,receipt_id,recorded_by,review_state)
        VALUES($1,$2,$3,'bank_transfer','live',100,'SAR',2,'succeeded','bank_transfer',$4,'sales','pending')`, [randomUUID(), order, target.id, receipt])
      await refused(transfer)
    })

    it('survives every scheduler pass: renewal, dunning, trial and free-base jobs touch neither its release nor its status', async () => {
      const renewing = await billedWorkspace(), locked = await billedWorkspace(), trialing = await billedWorkspace()
      const bare = await seedTenant(pool, 'manual')
      for (const workspace of [renewing, locked, trialing]) { await grant(workspace.tenantId, { replaces: 'billing' }); await deliver(workspace.tenantId) }
      await grant(bare)
      await deliver(bare)
      // Billing's own rows now say that everything is due, an unpaid invoice is overdue and the renewal is armed again: the jobs must still leave the grant alone.
      await pool.query(`INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,issued_at,due_at)
        SELECT gen_random_uuid(),customer_id,subscription_id,order_id,kind,'issued',currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,issued_at,due_at
        FROM invoices WHERE subscription_id=$1 AND status='void' ORDER BY created_at DESC LIMIT 1`, [renewing.subscription])
      await pool.query("UPDATE subscriptions SET renewal_at='2026-10-01',revision=revision+1 WHERE id=$1", [renewing.subscription])
      await pool.query("UPDATE renewals SET status='superseded' WHERE subscription_id=$1", [renewing.subscription])
      await pool.query(`INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,armed_at,trial_ended_at,cause,next_attempt_at)
        SELECT id,applied_revision_id,'2026-10-01','2026-10-01','2026-10-01','trial_end','2026-10-01' FROM subscriptions WHERE id=$1`, [locked.subscription])
      await pool.query("UPDATE subscriptions SET state='trialing',trial_ends_at='2026-10-01',renewal_at=NULL,revision=revision+1 WHERE id=$1", [trialing.subscription])
      await pool.query('UPDATE tenants SET post_trial_supported=true,excess_supported=true WHERE id=ANY($1::uuid[])', [[locked.tenantId, trialing.tenantId]])
      const tenants = [renewing.tenantId, locked.tenantId, trialing.tenantId, bare]
      const before = await Promise.all(tenants.map(entitlementOf))
      const failures: string[] = []
      await sweepEverything(failures)
      // The trial job's failure names no subscription, so this one is also asked for alone: it throws for its own row.
      expect(await expireTrials(pool, { now: later, subscription_id: trialing.subscription })).toEqual({ lapsed: [], deferred: [] })
      expect(await Promise.all(tenants.map(entitlementOf))).toEqual(before)
      // The sweep covers the whole database, so only failures naming these workspaces count: other rows may fail their own jobs.
      const own = [...tenants, renewing.subscription, locked.subscription, trialing.subscription]
      expect(failures.filter(failure => !failure.startsWith('vendor alert') && own.some(id => failure.includes(id)))).toEqual([])
      expect((await pool.query("SELECT count(*)::int AS n FROM shared_jobs WHERE control_tenant_id=ANY($1::uuid[]) AND payload->'authority'->>'commercial_valid_until' IS NOT NULL", [tenants])).rows[0].n).toBe(0)
      for (const tenant of tenants) expect(JSON.parse(await entitlementOf(tenant))[0][0]).toMatchObject({ source: 'manual', status: 'active' })
    }, 120_000)
  })
})
