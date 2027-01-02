import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { createHash, randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import type { Quote } from '@liwan/commercial-contracts'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { client, money, monthly, url } from './commercial-helpers.js'
import { NO_PRODUCTS } from '../billing-source/__tests__/support.js'
import { createRelease } from '../commercial/catalog-releases.js'
import { createBranchQuote } from '../commercial/customer-http.js'
import { processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { processFreeBaseLocks } from '../commercial/free-base-lock.js'
import { acceptQuote } from '../commercial/orders.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { createPaymentAttempt, handleProviderEvent } from '../commercial/payments.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { pushAiEntitlement } from '../commercial/ai-ledger.js'
import { startTrial } from '../commercial/trial.js'
import { expireTrials } from '../commercial/trial-expiry.js'
import { recordUsage } from '../commercial/usage.js'
import { migrate, transaction } from '../db.js'
import { assertReconfigureAuthority, runSubscriptionReconfigure } from '../shared/subscription-reconfigure.js'
import { fakeObserveRunner, reconcileAfterRestore } from '../shared/subscription-reconcile.js'

const suite = url ? describe.sequential : describe.skip
const REASON = 'Required features of an older release'
const POLICY_NO_TAX = '6f1c3d8e-0000-4000-8000-000000000002'
const AI_LIMITS = { 'ai.messages.monthly': null, 'ai.tool_calls.per_run': null, 'ai.tokens.monthly': null, 'ai.assist.monthly': 100, 'ai.output_tokens.per_run': null }
const DAY_MS = 86_400_000

/**
 * Every customer below bought on a release that has no maps module; the latest fixture says routes requires maps. The latest is
 * created without the push that follows a publication, as for a customer the push does not reach.
 */
suite('a delivery compiled on an older release carries what the latest one requires', () => {
  // The suite decides which release is the latest, so it does not share its database.
  const dbName = `liwan_control_scratch_required${randomUUID().replaceAll('-', '')}`
  const withDb = (name: string) => Object.assign(new URL(url!), { pathname: `/${name}` }).toString()
  const vendor: any = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage'] }
  const adapter = new SimulatorAdapter()
  const returnOrigin = fixedReturnOrigin('https://liwan.test')
  type Customer = { customer: string; tenant: string; subscription: string }
  let pool: Pool, api: ReturnType<typeof client>, created = false
  let latest: any, people: any, projects: any, plan: any, trialPlan: any
  let existing: Customer, plain: Customer, queued: Customer, trialing: Customer, trialOrder: string, queuedOrder: string

  async function onAdmin(sql: string) {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(sql) } finally { await admin.end() }
  }
  async function release(solution: unknown) {
    const version = `required-${randomUUID()}`
    await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published',$3,$4)",
      [randomUUID(), version, solution, createHash('sha256').update(JSON.stringify(solution)).digest('hex')])
    return (await createRelease(pool, { issuer: 'test', actorUid: 7 }, { catalog_version: version, reason: REASON }, NO_PRODUCTS)).release
  }
  async function publish(kind: 'bundles' | 'plans', body: Record<string, unknown>) {
    const draft = await api('POST', `/${kind}`, body)
    expect(draft.status, JSON.stringify(draft.body)).toBe(201)
    const valid = await api('POST', `/${kind}/${draft.body.id}/validate`, { edit_revision: 1, reason: REASON })
    expect(valid.status, JSON.stringify(valid.body)).toBe(200)
    const published = await api('POST', `/${kind}/${draft.body.id}/publish`, { edit_revision: valid.body.edit_revision, reason: REASON })
    expect(published.status, JSON.stringify(published.body)).toBe(200)
    return published.body
  }
  const sell = (from: any, app: string) => publish('bundles', { name: app, description: app, audience: { kind: 'public' }, catalog_release_id: from.id,
    selections: [{ app_id: app, feature_keys: from.applications.find((a: any) => a.id === app).features.filter((f: any) => f.kind === 'boolean').map((f: any) => f.key) }],
    domain_limits: {}, prices: [{ cadence: monthly, amount: money(5000) }] })
  const sellPlan = (trialDays: number) => publish('plans', { name: `Required ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR',
    prices: [{ cadence: monthly, amount: money(0) }], platform_limits: AI_LIMITS, included_bundle_revision_ids: [], optional_bundle_revision_ids: [people.id, projects.id],
    included_extra_branches: 0, extra_branch_prices: [{ cadence: monthly, amount: money(1000) }], extra_branches_limit: null, included_users: 3, included_storage_mb: 20480,
    storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }],
    storage_prices: [{ cadence: monthly, amount: money(0) }], policy_revision_id: POLICY_NO_TAX, trial_days: trialDays, grace_days: 7, auto_suspend: true, auto_renew_allowed: true })

  const request = (planId: string, bundles: any[], over: Record<string, unknown> = {}) => ({ kind: 'new' as const, plan_revision_id: planId,
    bundle_revision_ids: bundles.map(b => b.id), cadence: monthly, requested_extra_branches: 0, requested_users: 3, requested_storage_mb: 20480, ...over })
  async function tenantCustomer() {
    const customer = randomUUID(), tenant = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,post_trial_supported,excess_supported) VALUES($1,'Required','saas','shared_managed',$2,true,true,true)", [tenant, slug])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.test`, `liwan_scratch_${slug.slice(1)}`])
    await pool.query("INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,'Required',$2,'Manager',$3)", [customer, tenant, `${customer}@example.test`])
    return { customer, tenant }
  }
  /** Accepts the quote and pays what it asks for: an order that waits in the outbox. */
  async function accept(customer: string, quote: Quote) {
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }, vendor)
    if (quote.due_now.minor > 0) {
      const attempt = await createPaymentAttempt(pool, { order_id: order.id, customer_id: customer, adapter, returnOrigin })
      adapter.settle(attempt.provider_ref, 'succeeded')
      expect(await handleProviderEvent(pool, { provider: 'simulator', rawBody: adapter.webhookBody(attempt.provider_ref), headers: {}, adapter })).toMatchObject({ outcome: 'accepted' })
    }
    return order
  }
  const buy = async (customer: string, wanted: any) => accept(customer, await createQuoteForCustomer(pool, { customer_id: customer, request: wanted }))
  /** One more branch at its price, through the branch quote of the customer's subscription page. */
  async function addBranch(of: Customer) {
    await freshUsage(of, new Date())
    return accept(of.customer, await createBranchQuote(pool, of.customer, JSON.stringify({ add: [{ name: 'North' }] })))
  }
  async function change(of: Customer, planId: string, bundles: any[], over: Record<string, unknown>) {
    await freshUsage(of, new Date())
    return buy(of.customer, { ...request(planId, bundles, over), kind: 'change', subscription_id: of.subscription })
  }
  /** A fresh usage sample of zero for every limit the subscription holds, as the usage collector provides it. */
  async function freshUsage(of: Customer, at: Date) {
    const snapshot = (await pool.query('SELECT r.snapshot FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id WHERE s.id=$1', [of.subscription])).rows[0].snapshot
    const limits = Object.keys(snapshot.entitlement.features).filter(key => typeof snapshot.entitlement.features[key] === 'number')
    await recordUsage(pool, { tenant_id: of.tenant, observed_at: at, source: 'required-features', metrics: Object.fromEntries(limits.map(key => [key, 0])), limit_gates: Object.fromEntries(limits.map(key => [key, []])) })
  }
  /** What the tenant is handed for the job, answered with the receipt of a tenant that applied it. */
  const tenantRunner = (handed: SharedReconfigureJob[]) => async ({ job }: { job: SharedReconfigureJob }) => {
    // The host adapter checks the authority of the very job it is handed.
    await transaction(pool, tx => assertReconfigureAuthority(tx, job))
    handed.push(job)
    return { order_id: job.authority.order_id, tenant_id: job.binding.database, database: job.binding.database, target_revision_id: job.authority.target_revision_id,
      observed_entitlement_digest: job.authority.entitlement.digest, observed_at: new Date().toISOString(), root_company_id: 1, modules_installed: [],
      branch_bindings: job.authority.branches.apply.map((branch, index) => ({ branch_id: branch.branch_id, odoo_company_id: index + 2 })) } as never
  }
  /** Runs one job; returns what is stored for it and what the tenant was handed. */
  async function run(jobId: string) {
    const handed: SharedReconfigureJob[] = []
    await expect(runSubscriptionReconfigure(pool, jobId, tenantRunner(handed))).resolves.toMatchObject({ state: 'verified' })
    const stored = (await pool.query('SELECT payload FROM shared_jobs WHERE id=$1', [jobId])).rows[0].payload as SharedReconfigureJob
    return { stored: stored.authority, delivered: handed[0]!.authority }
  }
  async function jobOf(orderId: string): Promise<string> {
    await processFulfillmentOutbox(pool, { limit: 100 })
    return (await pool.query('SELECT job_id FROM fulfillment_effects WHERE order_id=$1', [orderId])).rows[0].job_id
  }
  const deliver = async (orderId: string) => run(await jobOf(orderId))
  async function subscriptionOf(owner: { customer: string; tenant: string }): Promise<Customer> {
    return { ...owner, subscription: (await pool.query('SELECT id FROM subscriptions WHERE customer_id=$1', [owner.customer])).rows[0].id }
  }

  beforeAll(async () => {
    await onAdmin(`CREATE DATABASE ${dbName}`)
    created = true
    pool = new Pool({ connectionString: withDb(dbName), max: 4 })
    api = client(pool)
    await migrate(pool, { allowEmptyDatabase: true })
    latest = JSON.parse((await readFile(new URL('../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url))).toString())
    // A test-only dependency: the release HR modules themselves are independent.
    const peopleTier = latest.tiers.find((tier: any) => tier.id === 'people')
    peopleTier.features.push('boolean:fieldwork.maps', 'boolean:fieldwork.routes')
    Object.assign(peopleTier.feature_modules, {
      'fieldwork.maps': { parent: 'hr.enabled' },
      'fieldwork.routes': { parent: 'hr.enabled', requires: ['fieldwork.maps'] },
    })
    const older = structuredClone(latest)
    for (const tier of older.tiers) {
      delete tier.feature_modules
      tier.features = tier.features.filter((feature: string) => feature !== 'boolean:fieldwork.maps')
    }
    const old = await release(older)
    people = await sell(old, 'people')
    projects = await sell(old, 'projects')
    plan = await sellPlan(0)
    trialPlan = await sellPlan(14)

    const owner = await tenantCustomer(), other = await tenantCustomer(), waiting = await tenantCustomer(), trial = await tenantCustomer()
    // Before the latest release nothing states a requirement, so the set goes out as it was compiled.
    const first = await deliver((await buy(owner.customer, request(plan.id, [people]))).id)
    expect(first.delivered.entitlement.features['fieldwork.routes']).toBe(true)
    expect(first.delivered.entitlement).toEqual(first.stored.entitlement)
    expect(first.delivered.entitlement.features).not.toHaveProperty(['fieldwork.maps'])
    existing = await subscriptionOf(owner)
    await deliver((await buy(other.customer, request(plan.id, [projects]))).id)
    plain = await subscriptionOf(other)
    queuedOrder = (await buy(waiting.customer, request(plan.id, [people]))).id
    queued = await subscriptionOf(waiting)
    const principal: any = { actor_id: '7', kind: 'customer', customer_id: trial.customer, tenant_id: trial.tenant, capabilities: ['subscription.manage'] }
    await startTrial(pool, { customer_id: trial.customer, request: request(trialPlan.id, [projects]), principal, now: new Date() })
    await deliver((await pool.query('SELECT id FROM orders WHERE customer_id=$1', [trial.customer])).rows[0].id)
    trialing = await subscriptionOf(trial)
    trialOrder = (await change(trialing, trialPlan.id, [projects, people], {})).id
    await release(latest)
  }, 120_000)
  afterAll(async () => {
    await pool?.end()
    if (created) await onAdmin(`DROP DATABASE ${dbName}`)
  })

  it('a branch added by an existing HR customer', async () => {
    const order = await addBranch(existing)
    const { stored, delivered } = await deliver(order.id)
    expect(delivered.branches.apply).toHaveLength(1)
    expect(stored.entitlement.features).not.toHaveProperty(['fieldwork.maps'])
    expect(delivered.entitlement.features).toEqual({ ...stored.entitlement.features, 'fieldwork.maps': true })
    // The digest names the revision, so the tenant, the receipt and a retry agree on it whatever the completion added.
    expect(delivered.entitlement.digest).toBe(stored.entitlement.digest)
    expect((await pool.query('SELECT fulfillment_state FROM orders WHERE id=$1', [order.id])).rows[0].fulfillment_state).toBe('applied')
  })

  it('an order accepted on the old release and fulfilled after the new one', async () => {
    const { stored, delivered } = await deliver(queuedOrder)
    expect(delivered.entitlement.features).toEqual({ ...stored.entitlement.features, 'fieldwork.maps': true })
    expect((await pool.query('SELECT applied_revision_id=$2 AS applied FROM subscriptions WHERE id=$1', [queued.subscription, delivered.target_revision_id])).rows[0].applied).toBe(true)
  })

  it('a trial that paid for HR: the fallback the tenant keeps for its trial end, and the lock that ends the trial', async () => {
    const during = await deliver(trialOrder)
    expect(during.stored.post_trial_features).toMatchObject({ 'fieldwork.routes': true, 'pmo.enabled': false })
    expect(during.delivered.entitlement.features).toEqual({ ...during.stored.entitlement.features, 'fieldwork.maps': true })
    expect(during.delivered.post_trial_features).toEqual({ ...during.stored.post_trial_features, 'fieldwork.maps': true })
    expect(during.delivered.post_trial_digest).toBe(during.stored.post_trial_digest)

    const ended = new Date(Date.now() + 15 * DAY_MS)
    expect(await expireTrials(pool, { now: ended, subscription_id: trialing.subscription })).toMatchObject({ lapsed: [trialing.subscription] })
    await freshUsage(trialing, ended)
    await processFreeBaseLocks(pool, { now: ended, adapter, subscription_id: trialing.subscription })
    const lock = (await pool.query("SELECT id FROM orders WHERE subscription_id=$1 AND idempotency_key LIKE 'free-base-lock:%'", [trialing.subscription])).rows[0]
    const after = await deliver(lock.id)
    expect(after.delivered.trial_ends_at).toBeNull()
    expect(after.stored.entitlement.features).toMatchObject({ 'fieldwork.routes': true, 'pmo.enabled': false })
    expect(after.delivered.entitlement.features).toEqual({ ...after.stored.entitlement.features, 'fieldwork.maps': true })
  })

  it('a customer without HR receives the compiled set byte for byte', async () => {
    const { stored, delivered } = await deliver((await change(plain, plan.id, [projects], { requested_users: 5 })).id)
    expect(JSON.stringify(delivered.entitlement.features)).toBe(JSON.stringify(stored.entitlement.features))
    expect(delivered).toEqual(stored)
    expect(delivered.entitlement.features).not.toHaveProperty(['fieldwork.maps'])
  })

  it('an AI push carries the applied set as it is, because the tenant takes only its AI values', async () => {
    await transaction(pool, tx => pushAiEntitlement(tx, existing.customer))
    const push = (await pool.query("SELECT id FROM shared_jobs WHERE control_tenant_id=$1 AND state='queued'", [existing.tenant])).rows
    expect(push).toHaveLength(1)
    const { stored, delivered } = await run(push[0].id)
    expect(delivered.ai_push).toBe(true)
    expect(delivered).toEqual(stored)
  })

  it('a restore repair, also when the order that applied the revision is no longer authorized', async () => {
    const row = (await pool.query(`SELECT s.applied_revision_id,r.snapshot,b.database_name,b.tenant_id FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id
      JOIN shared_registry_bindings b ON b.control_tenant_id=s.tenant_id WHERE s.id=$1`, [existing.subscription])).rows[0]
    const backup = randomUUID(), restore = randomUUID()
    await pool.query("INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by) VALUES($1,$2,$3,$4,$4,'{}'::jsonb,$5,$5,'/tmp/fixture-backup','verified','integration-fake:7')", [backup, existing.tenant, row.tenant_id, row.database_name, 'c'.repeat(64)])
    await pool.query("INSERT INTO shared_restore_approvals(id,backup_id,control_tenant_id,target_database,reason,expires_at) VALUES($1,$2,$3,$4,'integration fixture',now()+interval '1 hour')", [restore, backup, existing.tenant, row.database_name])
    await pool.query('UPDATE entitlement_releases SET authorized=false WHERE control_tenant_id=$1', [existing.tenant])
    const runner = fakeObserveRunner({ commercial_revision_id: row.applied_revision_id, commercial_digest: row.snapshot.entitlement.digest, status: 'active', commercial_valid_until: null, branches: [],
      features: { 'ai.balance.granted': 1, 'ai.allowance.trial': 0, 'ai.allowance.monthly': 0 } })
    const repair = await reconcileAfterRestore(pool, { tenant_id: existing.tenant, restore_id: restore, runner })
    const { stored, delivered } = await run(repair.job_id!)
    expect(delivered.entitlement.features).toEqual({ ...stored.entitlement.features, 'fieldwork.maps': true })
  })

  it('refuses, before anything is sent, a set that names a required feature as closed', async () => {
    const stricter = structuredClone(latest)
    stricter.tiers.find((tier: any) => tier.id === 'people').feature_modules['fieldwork.routes'].requires = ['fieldwork.maps', 'pmo.enabled']
    const order = await addBranch(queued)
    await release(stricter)
    const jobId = await jobOf(order.id)
    const handed: SharedReconfigureJob[] = []
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      await expect(runSubscriptionReconfigure(pool, jobId, tenantRunner(handed))).rejects.toThrow('features_invalid')
    } finally { log.mockRestore() }
    expect(handed).toHaveLength(0)
    const job = (await pool.query('SELECT state,journal FROM shared_jobs WHERE id=$1', [jobId])).rows[0]
    expect(job).toMatchObject({ state: 'needs_intervention', journal: { error_code: 'features_invalid', may_have_written: false } })
    expect((await pool.query('SELECT fulfillment_state,fulfillment_failure_code FROM orders WHERE id=$1', [order.id])).rows[0]).toEqual({ fulfillment_state: 'failed', fulfillment_failure_code: 'features_invalid' })
  })
})
