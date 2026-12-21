import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { mkdtemp, realpath, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { url, setup, client, monthly, money } from './commercial-helpers.js'
import { startTrial } from '../commercial/trial.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { activateBranches, listBranches } from '../commercial/branches.js'
import { transaction } from '../db.js'
import { applyReceipt, processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { recoverPaidFulfillment } from '../commercial/paid-fulfillment-recovery.js'
import { sendWorkspaceDelayNotices, WORKSPACE_RESOLUTION_WINDOW } from '../commercial/workspace-delay-notice.js'
import { allAttentionItems } from '../commercial/attention.js'
import { routesB } from '../commercial/routes-b.js'
import { readKnownSource } from '../shared/catalog-source.js'
import { DETACH_RESERVED_ONBOARDING } from './helpers/onboarding-detach.js'

const suite = url ? describe : describe.skip
suite('commercial first enrollment on scratch PostgreSQL', () => {
  const pool = new Pool({ connectionString: url, max: 8 })
  const actor = { issuer: `enroll-${randomUUID()}`, actorUid: 7 }
  let config: any, release: string
  beforeAll(async () => {
    vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
    const { version } = await setup(pool)
    release = (await client(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Enrollment regression' })).body.id
    const root = await realpath(await mkdtemp(join(tmpdir(), 'liwan-enroll-')))
    const runtime = { schemaVersion: 1, projectName: 'liwan-saas-enroll', composeFile: join(root, 'compose.yml'), envFile: join(root, 'runtime.env'), stateDir: root, domainSuffix: 'enrollment.test' }
    await writeFile(runtime.composeFile, 'services: {}\n'); await writeFile(runtime.envFile, '')
    await writeFile(join(root, 'runtime.json'), JSON.stringify(runtime))
    config = { installationId: actor.issuer, key: 'scratch-key'.repeat(8), inventoryPath: '/unused', stateDir: root, repositoryRoot: fileURLToPath(new URL('../../../..', import.meta.url)), python: 'python3', sharedRuntimeConfigPath: join(root, 'runtime.json'), tenantRegistryPath: join(root, 'registry.json') }
  })
  afterAll(async () => { vi.unstubAllEnvs(); await pool.end() })
  async function seed(admin = true, payment = 'paid', catalogReleaseId = release) {
    const customer = randomUUID(), subscription = randomUUID(), target = randomUUID(), order = randomUUID(), archive = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [customer, 'New customer', 'First admin', admin ? `${customer}@example.test` : null])
    await pool.query('INSERT INTO subscriptions(id,customer_id) VALUES($1,$2)', [subscription, customer])
    const entitlement = { catalog_release_id: catalogReleaseId, modules: ['liwan_core','liwan_platform','liwan_api'], features: { 'users.limit': 8 }, digest: 'a'.repeat(64), compiler_version: 1 }
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [target, subscription, { entitlement, period_end: '2027-01-01',branch_archive_ids:[archive] }, randomUUID()])
    await pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [subscription, target])
    await pool.query("INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'new',$4,$5,$6,'queued',$7,'test',100,'SAR',2)", [order, customer, subscription, randomUUID(), target, payment, randomUUID()])
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key) VALUES($1,'fulfillment.enqueue',$2,$3)", [randomUUID(), order, target])
    await pool.query("INSERT INTO commercial_branches(id,subscription_id,name,kind,billing,state,order_id) VALUES($1,$2,'Old extra','extra','paid','active',$3)",[archive,subscription,order])
    return { customer, subscription, order, target, entitlement,archive }
  }
  // The outbox is shared by every suite on this database: claim the whole backlog so each test reaches its own order.
  const process = () => processFulfillmentOutbox(pool, { limit: 1000, enrollment: { config } })
  it.each(['paid', 'not_required'])('links one %s new enrollment and waits for verified activation before reconfigure', async payment => {
    const s = await seed(true, payment)
    expect(await process()).toContainEqual({ order_id: s.order, reason: 'enrollment_pending' })
    const customer = (await pool.query('SELECT * FROM customers WHERE id=$1', [s.customer])).rows[0]
    expect(customer.tenant_id).toBe(customer.enrollment_request_id)
    expect((await pool.query('SELECT tenant_id FROM subscriptions WHERE id=$1', [s.subscription])).rows[0].tenant_id).toBe(customer.tenant_id)
    await process(); await process()
    const jobs = (await pool.query('SELECT * FROM shared_jobs WHERE control_tenant_id=$1', [customer.tenant_id])).rows
    expect(jobs).toHaveLength(1); expect(jobs[0].payload.operation).toBe('provision')
    expect(jobs[0].payload.catalog.tier).toBe('core')
    expect((await pool.query('SELECT status FROM commercial_outbox WHERE aggregate_id=$1', [s.order])).rows[0].status).toBe('pending')
    await pool.query("UPDATE tenants SET status='active' WHERE id=$1", [customer.tenant_id])
    await process()
    expect((await pool.query('SELECT status FROM commercial_outbox WHERE aggregate_id=$1', [s.order])).rows[0].status).toBe('pending')
    // Simulate the verified provision/publication boundary; no physical adapter is run.
    await pool.query("UPDATE shared_jobs SET state='verified',receipt=jsonb_build_object('status','verified','payloadDigest',payload_digest) WHERE id=$1", [jobs[0].id])
    await pool.query("UPDATE shared_onboardings SET stage='active' WHERE control_tenant_id=$1", [customer.tenant_id])
    await pool.query('UPDATE shared_registry_bindings SET enabled=true,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [customer.tenant_id])
    // Two workers holding the same expired claim still enqueue one reconfigure job: the row lock decides.
    const claimed=(await pool.query('SELECT * FROM commercial_outbox WHERE aggregate_id=$1',[s.order])).rows[0]
    const sameClaim={connect:pool.connect.bind(pool),query:(sql:string,params?:unknown[])=>/^\s*WITH due AS/.test(sql)?Promise.resolve({rows:[claimed]}):pool.query(sql,params as any[])} as unknown as Pool
    const processed=(await Promise.all([1,2].map(()=>processFulfillmentOutbox(sameClaim,{enrollment:{config}})))).flat()
    // One worker enqueues the job; the other either finds the work done or loses a Postgres deadlock and defers its row (retried later).
    const forOrder=processed.filter(x=>x.order_id===s.order)
    expect(forOrder.filter(x=>x.job_id)).toHaveLength(1)
    for(const x of forOrder.filter(x=>!x.job_id))expect(x.reason).toMatch(/deadlock detected/)
    await process()
    const reconfigure = (await pool.query("SELECT payload FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure'", [customer.tenant_id])).rows
    expect(reconfigure).toHaveLength(1); expect(reconfigure[0].payload.authority.entitlement).toEqual({modules:s.entitlement.modules,features:{...s.entitlement.features,'ai.balance.granted':0,'ai.allowance.trial':133333,'ai.allowance.monthly':0},digest:s.entitlement.digest,compiler_version:s.entitlement.compiler_version})
    expect(reconfigure[0].payload.authority.branches.archive).toEqual([s.archive])
    expect((await pool.query('SELECT state FROM commercial_branches WHERE id=$1',[s.archive])).rows[0].state).toBe('active')
    expect((await pool.query('SELECT status FROM commercial_outbox WHERE aggregate_id=$1', [s.order])).rows[0].status).toBe('done')
    expect((await pool.query('SELECT count(*)::int AS n FROM commercial_outbox WHERE kind=\'invitation.issue\' AND aggregate_id=$1',[s.subscription])).rows[0].n).toBe(0)
    const receipt={order_id:s.order,tenant_id:customer.tenant_id,target_revision_id:s.target,observed_entitlement_digest:s.entitlement.digest,observed_at:new Date().toISOString(),branch_bindings:[],root_company_id:1}
    await applyReceipt(pool,{order_id:s.order,receipt}); await applyReceipt(pool,{order_id:s.order,receipt})
    expect((await pool.query('SELECT state FROM commercial_branches WHERE id=$1',[s.archive])).rows[0].state).toBe('archived')
    expect((await pool.query('SELECT renewal_at::text AS renewal_at FROM subscriptions WHERE id=$1',[s.subscription])).rows[0].renewal_at).toBe('2027-01-01')
    expect((await pool.query("SELECT kind,billing,state,odoo_company_id FROM commercial_branches WHERE subscription_id=$1 AND kind='hq'",[s.subscription])).rows).toEqual([{kind:'hq',billing:'included',state:'active',odoo_company_id:1}])
    expect((await pool.query('SELECT count(*)::int AS n FROM commercial_outbox WHERE kind=\'invitation.issue\' AND aggregate_id=$1',[s.subscription])).rows[0].n).toBe(1)
    const renewal=randomUUID()
    await pool.query("INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'renewal',$4,$5,'paid','queued',$6,'test',100,'SAR',2)",[renewal,s.customer,s.subscription,randomUUID(),s.target,randomUUID()])
    await pool.query("INSERT INTO renewals(id,subscription_id,period_start,period_end,order_id,status) VALUES($1,$2,'2027-01-01','2027-02-01',$3,'paid')",[randomUUID(),s.subscription,renewal])
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key) VALUES($1,'fulfillment.enqueue',$2,$3)",[randomUUID(),renewal,s.target])
    await process(); await process()
    expect((await pool.query('SELECT renewal_at::text AS renewal_at FROM subscriptions WHERE id=$1',[s.subscription])).rows[0].renewal_at).toBe('2027-02-01')
    expect((await pool.query('SELECT fulfillment_state FROM orders WHERE id=$1',[renewal])).rows[0].fulfillment_state).toBe('applied')
    expect((await pool.query("SELECT count(*)::int AS n FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure'",[customer.tenant_id])).rows[0].n).toBe(1)
  })
  it('concurrent runs onboard once and a vendor edit between attempts replays the stored input', async () => {
    const s = await seed()
    await Promise.all([process(), process()])
    const counts = async () => (await pool.query(`SELECT (SELECT count(*)::int FROM shared_onboardings WHERE request_id=c.enrollment_request_id) AS onboardings,
      (SELECT count(*)::int FROM shared_registry_bindings WHERE control_tenant_id=c.enrollment_request_id) AS bindings,
      (SELECT count(*)::int FROM shared_jobs WHERE control_tenant_id=c.enrollment_request_id AND payload->>'operation'='provision') AS jobs
      FROM customers c WHERE c.id=$1`, [s.customer])).rows[0]
    expect(await counts()).toEqual({ onboardings: 1, bindings: 1, jobs: 1 })
    // Crash between onboarding and linking, then the vendor edits the customer before the retry.
    const requestId = (await pool.query('SELECT enrollment_request_id FROM customers WHERE id=$1', [s.customer])).rows[0].enrollment_request_id
    await pool.query('UPDATE customers SET tenant_id=NULL WHERE id=$1', [s.customer])
    await pool.query('UPDATE subscriptions SET tenant_id=NULL,revision=revision+1 WHERE id=$1', [s.subscription])
    await pool.query("UPDATE customers SET name='Renamed by vendor',admin_name='Other admin',admin_login='other@example.test' WHERE id=$1", [s.customer])
    await pool.query("UPDATE commercial_outbox SET next_attempt_at=now() WHERE aggregate_id=$1", [s.order])
    await Promise.all([process(), process()])
    expect(await counts()).toEqual({ onboardings: 1, bindings: 1, jobs: 1 })
    expect((await pool.query('SELECT status,attempts FROM commercial_outbox WHERE aggregate_id=$1', [s.order])).rows[0]).toEqual({ status: 'pending', attempts: 0 })
    expect((await pool.query('SELECT tenant_id FROM subscriptions WHERE id=$1', [s.subscription])).rows[0].tenant_id).toBe(requestId)
    expect((await pool.query('SELECT name,admin_login FROM shared_onboardings o JOIN tenants t ON t.id=o.control_tenant_id WHERE o.request_id=$1', [requestId])).rows[0]).toEqual({ name: 'New customer', admin_login: `${s.customer}@example.test` })
  })
  it('a provision job that needs an operator ends the wait: order needs_intervention, no credit note', async () => {
    const s = await seed()
    await pool.query("INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end) VALUES($1,$2,$3,$4,'initial','paid','SAR',2,100,15,115,'2026-01-01','2027-01-01')", [randomUUID(), s.customer, s.subscription, s.order])
    expect(await process()).toContainEqual({ order_id: s.order, reason: 'enrollment_pending' })
    await pool.query("UPDATE shared_jobs SET state='needs_intervention' WHERE control_tenant_id=(SELECT tenant_id FROM subscriptions WHERE id=$1) AND payload->>'operation'='provision'", [s.subscription])
    await pool.query('UPDATE commercial_outbox SET next_attempt_at=now() WHERE aggregate_id=$1', [s.order])
    expect(await process()).toContainEqual({ order_id: s.order, reason: 'provision_needs_intervention' })
    expect((await pool.query('SELECT fulfillment_state FROM orders WHERE id=$1', [s.order])).rows[0].fulfillment_state).toBe('needs_intervention')
    expect((await pool.query('SELECT status FROM invoices WHERE order_id=$1', [s.order])).rows[0].status).toBe('paid')
    expect((await pool.query('SELECT count(*)::int AS n FROM invoice_adjustments a JOIN invoices i ON i.id=a.invoice_id WHERE i.order_id=$1', [s.order])).rows[0].n).toBe(0)
    expect((await pool.query('SELECT status FROM commercial_outbox WHERE aggregate_id=$1', [s.order])).rows[0].status).toBe('failed')
  })
  /** A public 14-day trial plan with one free extra branch, published through the vendor API. */
  async function publishTrialPlan() {
    const api = client(pool)
    const draft = await api('POST', '/plans', { name: `New branches ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR', prices: [{ cadence: monthly, amount: money(10000) }], platform_limits: {}, included_bundle_revision_ids: [], optional_bundle_revision_ids: [], included_extra_branches: 1, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }], extra_branches_limit: 8, included_users: 3, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }], storage_prices: [{ cadence: monthly, amount: money(0) }], policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: 14, grace_days: 0, auto_suspend: true, auto_renew_allowed: true })
    const validated = await api('POST', `/plans/${draft.body.id}/validate`, { edit_revision: 1, reason: 'New branches regression' })
    const plan = (await api('POST', `/plans/${draft.body.id}/publish`, { edit_revision: validated.body.edit_revision, reason: 'New branches regression' })).body
    return plan
  }
  it('a new customer trial without tenant reserves three extras and enrollment links all pending branches', async () => {
    const plan = await publishTrialPlan()
    const customer = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [customer, 'New branches customer', 'Admin', `${customer}@example.test`])
    const vendor: any = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage', 'vendor.tenants.manage'] }
    // In shared mode a tenantless customer's first order is its trial (a paid first order is refused).
    const { order } = await startTrial(pool, { customer_id: customer, request: { kind: 'new', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: 3, requested_users: 3, requested_storage_mb: 0 }, principal: vendor })
    expect(order).toMatchObject({ kind: 'new', payment_state: 'not_required' })
    const quote = (await pool.query('SELECT payload FROM commercial_quotes WHERE id=$1', [order.quote_id])).rows[0].payload
    const pending = (await pool.query('SELECT id,name,billing,state,tenant_id FROM commercial_branches WHERE subscription_id=$1 ORDER BY name', [order.subscription_id])).rows
    expect(pending.map(({ id, ...branch }) => branch)).toEqual([
      { name: 'Branch 1', billing: 'free_extra', state: 'pending', tenant_id: null },
      { name: 'Branch 2', billing: 'paid', state: 'pending', tenant_id: null },
      { name: 'Branch 3', billing: 'paid', state: 'pending', tenant_id: null },
    ])
    expect(await listBranches(pool, order.subscription_id)).toMatchObject({ total: 3, hq: 1, free_extra_used: 1, free_extra_allowed: 1, paid: 2 })
    await expect(transaction(pool, c => activateBranches(c, { order_id: order.id, bindings: [{ branch_id: pending[0].id, odoo_company_id: 2 }] }))).rejects.toMatchObject({ code: 'branch_not_pending' })
    await expect(applyReceipt(pool, { order_id: order.id, receipt: { order_id: order.id, tenant_id: customer, target_revision_id: order.target_revision_id, observed_entitlement_digest: quote.entitlement_digest, observed_at: new Date().toISOString(), branch_bindings: [] } })).rejects.toThrow('tenant_required')
    expect(await process()).toContainEqual({ order_id: order.id, reason: 'enrollment_pending' })
    const tenant = (await pool.query('SELECT tenant_id FROM subscriptions WHERE id=$1', [order.subscription_id])).rows[0].tenant_id
    expect(tenant).toEqual(expect.any(String))
    expect((await pool.query('SELECT tenant_id,state FROM commercial_branches WHERE subscription_id=$1', [order.subscription_id])).rows).toEqual(Array.from({ length: 3 }, () => ({ tenant_id: tenant, state: 'pending' })))
    await process()
    expect((await pool.query('SELECT tenant_id FROM commercial_branches WHERE subscription_id=$1', [order.subscription_id])).rows).toEqual(Array.from({ length: 3 }, () => ({ tenant_id: tenant })))
  })
  it('recovers a first trial whose provisioning failed: one tenant, one invitation, one delay notice, 14 days from delivery', async () => {
    const plan = await publishTrialPlan()
    const customer = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [customer, 'Late workspace', 'Admin', `${customer}@example.test`])
    const vendor: any = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage', 'vendor.tenants.manage'] }
    const { order } = await startTrial(pool, { customer_id: customer, request: { kind: 'new', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: 0, requested_users: 3, requested_storage_mb: 0 }, principal: vendor })
    // The trial was started two days ago and provisioning was down since: the 14 days were counted from the start.
    await pool.query("UPDATE orders SET created_at=now()-interval '2 days' WHERE id=$1", [order.id])
    await pool.query("UPDATE subscriptions SET trial_ends_at=now()+interval '12 days',revision=revision+1 WHERE id=$1", [order.subscription_id])
    const trialEnd = async () => new Date((await pool.query('SELECT trial_ends_at FROM subscriptions WHERE id=$1', [order.subscription_id])).rows[0].trial_ends_at).getTime()
    const mine = (sql: string, id: string = order.subscription_id) => pool.query(sql, [id]).then(r => r.rows)
    const mail = { send: vi.fn(async () => ({ accepted: true, provider_message_id: 'delay' })) }

    // Provisioning keeps failing (no shared runtime): the enqueue retries run out and the order ends failed.
    await pool.query('UPDATE commercial_outbox SET attempts=9 WHERE aggregate_id=$1', [order.id])
    expect(await processFulfillmentOutbox(pool, { limit: 1000, enrollment: { config: {} as any } })).toContainEqual({ order_id: order.id, reason: 'shared_adapter_unavailable' })
    expect((await pool.query('SELECT fulfillment_state,cancelled FROM orders WHERE id=$1', [order.id])).rows[0]).toEqual({ fulfillment_state: 'failed', cancelled: false })

    // The visitor hears once that the workspace is late, however often the scheduler runs.
    // The scratch database is shared with the other cases here, so count this customer's mail only.
    const notices = () => (mail.send.mock.calls as any[][]).map(call => call[0]).filter(message => message.to === `${customer}@example.test`)
    await sendWorkspaceDelayNotices(pool, { now: new Date(), mail })
    await sendWorkspaceDelayNotices(pool, { now: new Date(), mail })
    expect(notices()).toHaveLength(1)
    expect(notices()[0]).toMatchObject({ text: expect.stringContaining('LiwanOS') })
    expect(notices()[0].text).toContain('بريد دعوة')
    expect(notices()[0].text).toContain('invitation email')
    expect(notices()[0].text).not.toContain('نسيت كلمة المرور')
    expect(notices()[0].text).not.toContain('Forgot password')
    expect(notices()[0].text).not.toContain('تسليم المساحة')
    // The notice names the team handling it and the expected resolution window, and the vendor sees the failed order in attention.
    expect(notices()[0].text).toContain(WORKSPACE_RESOLUTION_WINDOW.ar)
    expect(notices()[0].text).toContain(WORKSPACE_RESOLUTION_WINDOW.en)
    expect((await allAttentionItems(pool)).find(item => item.customer_id === customer && item.kind === 'stalled_activation')).toMatchObject({ detail: 'failed' })

    // Recovery retries the same order; nothing was provisioned yet and no invitation is queued.
    await recoverPaidFulfillment(pool, new Date(Date.now() + 6 * 60_000))
    expect(await process()).toContainEqual({ order_id: order.id, reason: 'enrollment_pending' })
    const tenant = (await pool.query('SELECT tenant_id FROM subscriptions WHERE id=$1', [order.subscription_id])).rows[0].tenant_id
    expect(tenant).toEqual(expect.any(String))
    const provision = (await pool.query("SELECT id FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='provision'", [tenant])).rows
    expect(provision).toHaveLength(1)
    await pool.query("UPDATE tenants SET status='active' WHERE id=$1", [tenant])
    await pool.query("UPDATE shared_jobs SET state='verified',receipt=jsonb_build_object('status','verified','payloadDigest',payload_digest) WHERE id=$1", [provision[0].id])
    await pool.query("UPDATE shared_onboardings SET stage='active' WHERE control_tenant_id=$1", [tenant])
    await pool.query('UPDATE shared_registry_bindings SET enabled=true,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [tenant])
    const before = Date.now()
    await process(); await process()
    // The trial now runs 14 days from delivery, in the subscription and in the authority sent to the tenant.
    const ends = await trialEnd()
    expect(ends).toBeGreaterThanOrEqual(before + 14 * 86_400_000 - 1000)
    expect(ends).toBeLessThanOrEqual(Date.now() + 14 * 86_400_000 + 1000)
    const reconfigure = await mine("SELECT payload->'authority'->>'trial_ends_at' AS ends FROM shared_jobs WHERE control_tenant_id=(SELECT tenant_id FROM subscriptions WHERE id=$1) AND payload->>'operation'='reconfigure'")
    expect(reconfigure).toHaveLength(1)
    expect(new Date(reconfigure[0].ends).getTime()).toBe(ends)

    const snapshot = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [order.target_revision_id])).rows[0].snapshot
    const receipt = { order_id: order.id, tenant_id: tenant, target_revision_id: order.target_revision_id, observed_entitlement_digest: snapshot.entitlement.digest, observed_at: new Date().toISOString(), branch_bindings: [], root_company_id: 1 }
    await applyReceipt(pool, { order_id: order.id, receipt })
    // Replaying every step creates no second tenant, job or invitation and no second notice.
    await recoverPaidFulfillment(pool, new Date(Date.now() + 200 * 60_000)); await process(); await applyReceipt(pool, { order_id: order.id, receipt })
    await sendWorkspaceDelayNotices(pool, { now: new Date(Date.now() + 3600_000), mail })
    expect(await mine("SELECT count(*)::int AS n FROM commercial_outbox WHERE kind='invitation.issue' AND aggregate_id=$1::text")).toEqual([{ n: 1 }])
    expect(await mine("SELECT count(*)::int AS n FROM shared_jobs WHERE control_tenant_id=(SELECT tenant_id FROM subscriptions WHERE id=$1) AND payload->>'operation'='provision'")).toEqual([{ n: 1 }])
    expect(await mine("SELECT count(*)::int AS n FROM shared_onboardings WHERE request_id=(SELECT enrollment_request_id FROM customers WHERE id=$1)", customer)).toEqual([{ n: 1 }])
    expect(notices()).toHaveLength(1)
  })
  it('an on-time first trial keeps the date set when it started and sends no delay notice', async () => {
    const plan = await publishTrialPlan()
    const customer = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [customer, 'Prompt workspace', 'Admin', `${customer}@example.test`])
    const vendor: any = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage', 'vendor.tenants.manage'] }
    const { order } = await startTrial(pool, { customer_id: customer, request: { kind: 'new', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: 0, requested_users: 3, requested_storage_mb: 0 }, principal: vendor })
    const mail = { send: vi.fn(async () => ({ accepted: true, provider_message_id: 'x' })) }
    const signedUp = (await pool.query('SELECT trial_ends_at FROM subscriptions WHERE id=$1', [order.subscription_id])).rows[0].trial_ends_at
    await sendWorkspaceDelayNotices(pool, { now: new Date(), mail })
    await process()
    const tenant = (await pool.query('SELECT tenant_id FROM subscriptions WHERE id=$1', [order.subscription_id])).rows[0].tenant_id
    const provision = (await pool.query("SELECT id FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='provision'", [tenant])).rows[0].id
    await pool.query("UPDATE tenants SET status='active' WHERE id=$1", [tenant])
    await pool.query("UPDATE shared_jobs SET state='verified',receipt=jsonb_build_object('status','verified','payloadDigest',payload_digest) WHERE id=$1", [provision])
    await pool.query("UPDATE shared_onboardings SET stage='active' WHERE control_tenant_id=$1", [tenant])
    await pool.query('UPDATE shared_registry_bindings SET enabled=true,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [tenant])
    await process(); await process()
    expect((await pool.query('SELECT trial_ends_at FROM subscriptions WHERE id=$1', [order.subscription_id])).rows[0].trial_ends_at).toEqual(signedUp)
    expect((mail.send.mock.calls as any[][]).filter(call => call[0].to === `${customer}@example.test`)).toHaveLength(0)
  })
  it('onboards afresh the order of a customer whose reserved onboarding was detached by clearing its request id (runbook 4.1.5, remedy B)', async () => {
    const s = await seed(true, 'not_required')
    // A reservation that never left the first step: its tenant and onboarding rows exist, no job, and the customer is not linked to a workspace.
    const old = randomUUID(), tag = old.replaceAll('-', '').slice(0, 12)
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Old','saas','dedicated_managed',$2,true)", [old, `t-${old}`])
    await pool.query(`INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name)
      VALUES($1,$1,'i',1,$2,'A','a@acme.test',$3,$4,$5)`, [old, 'd'.repeat(64), `w${tag}.old.test`, `t${tag}`, `db_${tag}`])
    await pool.query('UPDATE customers SET enrollment_request_id=$2 WHERE id=$1', [s.customer, old])
    expect((await pool.query(DETACH_RESERVED_ONBOARDING, [old])).rows).toEqual([{ request_id: old }])

    expect(await process()).toContainEqual({ order_id: s.order, reason: 'enrollment_pending' })

    const customer = (await pool.query('SELECT enrollment_request_id,tenant_id FROM customers WHERE id=$1', [s.customer])).rows[0]
    expect(customer.enrollment_request_id).toEqual(expect.any(String))
    expect(customer.enrollment_request_id).not.toBe(old)
    expect(customer.tenant_id).toBe(customer.enrollment_request_id)
    expect((await pool.query('SELECT job_id IS NOT NULL AS has_job FROM shared_onboardings WHERE request_id=$1', [customer.enrollment_request_id])).rows).toEqual([{ has_job: true }])
    expect((await pool.query('SELECT job_id,admin_name,admin_login FROM shared_onboardings WHERE request_id=$1', [old])).rows).toEqual([{ job_id: null, admin_name: null, admin_login: null }])
  })
  it('a first trial blocked on a provision job that needs an operator rejoins the retries once the job is repaired', async () => {
    const s = await seed(true, 'not_required')
    expect(await process()).toContainEqual({ order_id: s.order, reason: 'enrollment_pending' })
    const tenant = (await pool.query('SELECT tenant_id FROM subscriptions WHERE id=$1', [s.subscription])).rows[0].tenant_id
    const job = (await pool.query("SELECT id FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='provision'", [tenant])).rows[0].id
    await pool.query("UPDATE shared_jobs SET state='needs_intervention' WHERE id=$1", [job])
    await pool.query('UPDATE commercial_outbox SET next_attempt_at=now() WHERE aggregate_id=$1', [s.order])
    expect(await process()).toContainEqual({ order_id: s.order, reason: 'provision_needs_intervention' })
    const state = async () => (await pool.query('SELECT fulfillment_state FROM orders WHERE id=$1', [s.order])).rows[0].fulfillment_state
    const retries = async () => (await pool.query("SELECT count(*)::int AS n FROM commercial_outbox WHERE aggregate_id=$1 AND dedupe_key LIKE 'retry:%'", [s.order])).rows[0].n
    // While the job still needs the operator the order is left alone, hour after hour.
    await recoverPaidFulfillment(pool, new Date(Date.now() + 61 * 60_000)); await recoverPaidFulfillment(pool, new Date(Date.now() + 200 * 60_000))
    expect(await state()).toBe('needs_intervention'); expect(await retries()).toBe(0)
    // The operator repairs the job: the next hourly pass re-queues the order, once.
    await pool.query("UPDATE tenants SET status='active' WHERE id=$1", [tenant])
    await pool.query("UPDATE shared_jobs SET state='verified',receipt=jsonb_build_object('status','verified','payloadDigest',payload_digest) WHERE id=$1", [job])
    await pool.query("UPDATE shared_onboardings SET stage='active' WHERE control_tenant_id=$1", [tenant])
    await pool.query('UPDATE shared_registry_bindings SET enabled=true,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [tenant])
    await recoverPaidFulfillment(pool, new Date(Date.now() + 400 * 60_000))
    expect(await retries()).toBe(1); expect(await state()).not.toBe('needs_intervention')
    await process(); await process()
    expect((await pool.query("SELECT count(*)::int AS n FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='reconfigure'", [tenant])).rows[0].n).toBe(1)
    expect((await pool.query("SELECT count(*)::int AS n FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='provision'", [tenant])).rows[0].n).toBe(1)
  })
  it('accepts optional enrollment identity and rejects malformed administrator email',async()=>{
    const api=async(_method:string,_path:string,body:unknown)=>{
      try{const r=await routesB(pool,{method:'POST',pathname:'/v1/commercial/customers',search:'',issuer:'test',actor:7,capabilities:['vendor.tenants.manage','vendor.subscriptions.manage'],stepUpFresh:true,raw:JSON.stringify(body)},new URL('http://localhost/v1/commercial/customers'));return {status:r!.status,body:r!.data}}
      catch(e){return {status:(e as {status:number}).status}}
    }
    const created=await api('POST','/customers',{name:'HTTP enrollment',admin_name:'Admin',admin_login:'admin@example.test'})
    expect(created).toMatchObject({status:201,body:{admin_name:'Admin',admin_login:'admin@example.test',enrollment_request_id:null}})
    expect(await api('POST','/customers',{name:'Bad email',admin_login:'not-email'})).toMatchObject({status:422})
    expect(await api('POST','/customers',{name:'Legacy customer'})).toMatchObject({status:201,body:{admin_login:null}})
  })
  it('a forged HTTP-shaped commercial service actor has no enrollment authority',async()=>{
    const {requireOnboardingAuthority}=await import('../shared/onboarding.js')
    const c=await pool.connect()
    try{await expect(requireOnboardingAuthority(c,{issuer:`${config.installationId}:commercial-fulfillment`,actorUid:1})).rejects.toThrow('shared_onboarding_forbidden')}finally{c.release()}
  })
  async function enrolledJob(payment = 'paid') {
    const s = await seed(true, payment)
    await process()
    const row = (await pool.query('SELECT j.* FROM shared_jobs j JOIN subscriptions s ON s.tenant_id=j.control_tenant_id WHERE s.id=$1', [s.subscription])).rows[0]
    // Isolate dispatcher selection without changing any authorization predicate.
    const scoped = { connect: pool.connect.bind(pool), query: (sql: string) => pool.query(sql.startsWith('SELECT queued.id') ? sql.replace("WHERE queued.state='queued'", `WHERE queued.id='${row.id}' AND queued.state='queued'`) : sql) } as unknown as Pool
    return { ...s, row, scoped }
  }
  it.each(['paid', 'not_required'])('dispatches %s commercial service provision without vendor membership', async payment => {
    const { dispatchSharedOnce } = await import('../shared/job-dispatcher.js')
    const s = await enrolledJob(payment)
    const observe = vi.fn(async () => ({ state: 'unknown' })), applyFenced = vi.fn()
    expect(await dispatchSharedOnce(s.scoped, { observe, applyFenced })).toMatchObject({ state: 'needs_intervention' })
    expect(observe).toHaveBeenCalled(); expect(applyFenced).not.toHaveBeenCalled()
    expect((await pool.query('SELECT attempt_id FROM shared_jobs WHERE id=$1', [s.row.id])).rows[0].attempt_id).not.toBeNull()
  })
  it.each(['unpaid', 'cancelled', 'unlinked'])('does not dispatch %s service enrollment and direct claim quarantines it', async invalid => {
    const { dispatchSharedOnce } = await import('../shared/job-dispatcher.js')
    const { runSharedJob } = await import('../shared/job-worker.js')
    const s = await enrolledJob()
    if (invalid === 'cancelled') await pool.query('UPDATE orders SET cancelled=true WHERE id=$1', [s.order])
    else if (invalid === 'unlinked') await pool.query('UPDATE customers SET enrollment_request_id=NULL WHERE id=$1', [s.customer])
    else await pool.query("UPDATE orders SET payment_state='refunded' WHERE id=$1", [s.order])
    const observe = vi.fn(), applyFenced = vi.fn()
    expect(await dispatchSharedOnce(s.scoped, { observe, applyFenced })).toEqual({ state: 'idle' })
    expect(await runSharedJob(pool, s.row.id, { observe, applyFenced })).toEqual({ state: 'needs_intervention', reason: 'enrollment_authority_invalid' })
    expect(observe).not.toHaveBeenCalled(); expect(applyFenced).not.toHaveBeenCalled()
    expect((await pool.query('SELECT state FROM shared_jobs WHERE id=$1', [s.row.id])).rows[0].state).toBe('needs_intervention')
  })
  it('quarantines commercial authority revoked after claim before an effect', async () => {
    const { runSharedJob } = await import('../shared/job-worker.js')
    const s = await enrolledJob(), applyFenced = vi.fn()
    expect(await runSharedJob(pool, s.row.id, { observe: async () => { await pool.query('UPDATE orders SET cancelled=true WHERE id=$1', [s.order]); return { state: 'absent' } }, applyFenced })).toEqual({ state: 'needs_intervention', reason: 'enrollment_authority_invalid' })
    expect(applyFenced).not.toHaveBeenCalled()
    expect((await pool.query('SELECT state FROM shared_jobs WHERE id=$1', [s.row.id])).rows[0].state).toBe('needs_intervention')
  })
  it('missing administrator stays pending with an actionable enrollment reason', async () => {
    const s = await seed(false)
    expect(await process()).toContainEqual({ order_id: s.order, reason: 'enrollment_admin_missing' })
    expect((await pool.query('SELECT status,payload FROM commercial_outbox WHERE aggregate_id=$1', [s.order])).rows[0]).toMatchObject({ status: 'pending', payload: { reason: 'tenant_required', enrollment_reason: 'enrollment_admin_missing' } })
  })
  it('does not reserve a tenant for an unreleased order', async () => {
    const s = await seed(true, 'awaiting_payment')
    expect(await process()).toContainEqual({ order_id: s.order, reason: 'order_not_released' })
    expect((await pool.query('SELECT enrollment_request_id FROM customers WHERE id=$1', [s.customer])).rows[0].enrollment_request_id).toBeNull()
  })
  // Register the real release after the engine-fixture cases, which use the latest release.
  it('queues paid enrollment from the current published release with its mandatory core modules', async () => {
    const source = await readKnownSource(config.repositoryRoot)
    const solution = JSON.parse(source.bytes.toString())
    const version = `commercial-${randomUUID()}`
    await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published',$3,$4)",
      [randomUUID(), version, solution, source.sha256])
    const registered = await client(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Published catalog enrollment regression' })
    expect(registered.status).toBe(201)

    const { order, subscription } = await seed(true, 'paid', registered.body.id)
    expect(await process()).toContainEqual({ order_id: order, reason: 'enrollment_pending' })
    const jobs = (await pool.query('SELECT j.payload FROM shared_jobs j JOIN subscriptions s ON s.tenant_id=j.control_tenant_id WHERE s.id=$1', [subscription])).rows
    expect(jobs).toEqual([{
      payload: expect.objectContaining({
        operation: 'provision',
        catalog: { version, tier: 'core', sourceSha256: source.sha256 },
        policy: expect.objectContaining({ modules: expect.arrayContaining(solution.tiers.find((tier: {id: string}) => tier.id === 'core').modules) }),
      }),
    }])
  })
})
