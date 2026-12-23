import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { setAiBillingSettings } from '../../commercial/ai-billing-settings.js'
import { aiBillingSettings, grantedUnits, liveAiFeatures, pushAiEntitlement, pushAiIfStale, sweepAi } from '../../commercial/ai-ledger.js'
import { createRelease } from '../../commercial/catalog-releases.js'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import type { Config } from '../../config.js'
import { transaction } from '../../db.js'
import { writeSourceStatus } from '../../entitlements/lifecycle.js'
import { switchSource } from '../../entitlements/source.js'
import { insertRelease, markApplied, type ReleaseSource } from '../../entitlements/store.js'
import { fixture, FIXTURE_SECRET, signatureHeader } from '../../events/__tests__/fixtures.js'
import { createEventReceiver } from '../../events/receiver.js'
import { runSubscriptionReconfigure } from '../../shared/subscription-reconfigure.js'
import { recordPaidInvoice, resolveHeldCredits } from '../credits.js'
import { billingSourceHandlers } from '../handlers.js'
import type { BillingSourceContext } from '../mapping.js'
import { applySnapshot } from '../snapshot-store.js'
import { MAPPING, seedTenant, snapshotOf } from './support.js'

const suite = url ? describe : describe.skip
const PACK = 100_000

suite('AI balance of a workspace without a billing subscription', () => {
  const pool = new Pool({ connectionString: url, max: 8 })
  const ctx: BillingSourceContext = { mapping: MAPPING, now: () => new Date() }
  let counter = 0
  const nextId = () => Date.now() * 10 + ++counter

  beforeAll(async () => {
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: version, reason: 'AI balance by tenant tests' })
  })
  afterAll(async () => { await pool.end() })

  async function applyRelease(tenant: string, source: ReleaseSource, revisionId: string = randomUUID()) {
    const id = randomUUID()
    await insertRelease(pool, { id, tenantId: tenant, source, revisionId,
      entitlement: { modules: ['liwan_core'], features: { 'tasks.enabled': true }, digest: '1'.repeat(64), compiler_version: 1 } })
    await markApplied(pool, id)
  }
  async function customerOf(tenant: string | null) {
    const customer = randomUUID()
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'By tenant',$2)", [customer, tenant])
    return customer
  }
  /** A workspace sold through the billing source: its customer is linked by customers.tenant_id and has no row in `subscriptions`. */
  async function sourceFed() {
    const tenant = await seedTenant(pool)
    const customer = await customerOf(tenant)
    await applyRelease(tenant, 'billing_source')
    return { tenant, customer }
  }
  /** A workspace billing feeds. Its applied release follows the revision its subscription applied, as billing's triggers keep it. */
  async function billingFed(applied = true) {
    const tenant = await seedTenant(pool, 'billing')
    const customer = await customerOf(tenant)
    const subscription = randomUUID(), revision = randomUUID()
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,'active')", [subscription, customer, tenant])
    if (applied) {
      await pool.query("INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,'{}'::jsonb,$3)", [revision, subscription, randomUUID()])
      await applyRelease(tenant, 'billing', revision)
      await pool.query('UPDATE subscriptions SET applied_revision_id=$2,revision=revision+1 WHERE id=$1', [subscription, revision])
    }
    return { tenant, customer }
  }
  /** Stores a Liwan subscription of a new customer reference and binds it to the tenant. */
  async function subscribe(tenant: string) {
    const ref = `CUST-${randomUUID()}`, id = nextId(), customerId = nextId()
    const store = (revision: number, status: 'active' | 'ended') => transaction(pool, client =>
      applySnapshot(client, snapshotOf({ id, revision, status, customer: { id: customerId, external_ref: ref } }), 'event', ctx))
    await store(1, 'active')
    await pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [id, tenant])
    return { ref, id }
  }
  const buy = async (ref: string, quantity = 1) => {
    const invoiceId = nextId()
    await transaction(pool, client => recordPaidInvoice(client, { invoice_id: invoiceId, customer_external_ref: ref, lines: [{ product_code: 'AI-CREDIT-100', quantity }] }, ctx))
    return invoiceId
  }
  const resolve = (ref: string) => transaction(pool, client => resolveHeldCredits(client, ref, ctx))
  const credits = async (invoiceId: number) => (await pool.query('SELECT state,cause,amount::text AS amount,control_tenant_id FROM billing_source_pack_credits WHERE invoice_id=$1', [invoiceId])).rows
  const jobs = async (tenant: string) => (await pool.query('SELECT id,state,payload,journal FROM shared_jobs WHERE control_tenant_id=$1 ORDER BY created_at,id', [tenant])).rows
  const billingRows = async (customer: string, tenant: string) => (await pool.query('SELECT 1 FROM subscriptions WHERE customer_id=$1 OR tenant_id=$2', [customer, tenant])).rowCount

  /** The tenant's side of a delivery: it confirms what it was handed, and what it was handed is kept. */
  function tenantRunner() {
    const handed: SharedReconfigureJob[] = []
    const runner = async ({ job }: { job: SharedReconfigureJob }) => {
      handed.push(job)
      return { order_id: job.authority.order_id, tenant_id: job.binding.database, database: job.binding.database, target_revision_id: job.authority.target_revision_id,
        observed_entitlement_digest: job.authority.entitlement.digest, observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [], root_company_id: 1 }
    }
    return { handed, runner }
  }
  /** Runs the tenant's only job and returns the AI balance the tenant was handed. */
  async function deliverOnly(tenant: string) {
    const queued = await jobs(tenant)
    expect(queued.map(job => job.state)).toEqual(['queued'])
    const { handed, runner } = tenantRunner()
    await expect(runSubscriptionReconfigure(pool, queued[0]!.id, runner)).resolves.toMatchObject({ state: 'verified' })
    expect((await jobs(tenant)).map(job => job.state)).toEqual(['verified'])
    expect(handed).toHaveLength(1)
    expect(handed[0]!.controlTenantId).toBe(tenant)
    return handed[0]!.authority.entitlement.features['ai.balance.granted']
  }

  /** The event receiver with this source's handlers, called as the Liwan instance calls it. */
  function receiver() {
    const config = { billingSource: { sourceUrl: 'https://liwan.example.com', mapping: MAPPING, pullIntervalMs: 300_000, alertAfterMs: 1_800_000 } } as unknown as Config
    const paid = fixture('finance.invoice.paid')
    const receive = createEventReceiver({ pool, secret: FIXTURE_SECRET, handlers: billingSourceHandlers({ pool, config }), now: () => paid.signed.t })
    return (envelopeId: string, invoiceId: number, ref: string) => {
      const body = JSON.stringify({ ...paid.event, id: envelopeId, data: { invoice_id: invoiceId, customer_external_ref: ref, lines: [{ product_code: 'AI-CREDIT-100', quantity: 2 }] } })
      return receive(Buffer.from(body), { 'liwan-signature': signatureHeader(FIXTURE_SECRET, paid.signed.t, body) })
    }
  }
  const RECEIVED = { status: 200, data: { received: true } }

  it('a paid pack is credited once, queued once and ends verified in the workspace with the granted units', async () => {
    const { tenant, customer } = await sourceFed()
    const { ref } = await subscribe(tenant)
    const invoiceId = await buy(ref, 3)
    expect(await credits(invoiceId)).toEqual([{ state: 'credited', cause: null, amount: String(3 * PACK), control_tenant_id: tenant }])
    expect(await grantedUnits(pool, customer)).toBe(3 * PACK)
    expect(await deliverOnly(tenant)).toBe(3 * PACK)
    expect(await billingRows(customer, tenant)).toBe(0)
  })

  it('the same pack under two envelope ids, together and resolved again, credits once and queues once', async () => {
    const { tenant, customer } = await sourceFed()
    const { ref } = await subscribe(tenant)
    const send = receiver(), invoiceId = nextId()
    expect(await Promise.all([send(randomUUID(), invoiceId, ref), send(randomUUID(), invoiceId, ref)])).toEqual([RECEIVED, RECEIVED])
    await resolve(ref)
    expect(await credits(invoiceId)).toHaveLength(1)
    expect(await grantedUnits(pool, customer)).toBe(2 * PACK)
    expect(await deliverOnly(tenant)).toBe(2 * PACK)
    // Once delivered, neither another envelope nor another resolve credits or queues again.
    expect(await send(randomUUID(), invoiceId, ref)).toEqual(RECEIVED)
    await resolve(ref)
    expect(await grantedUnits(pool, customer)).toBe(2 * PACK)
    expect(await jobs(tenant)).toHaveLength(1)
  })

  it('a failure between the ledger write and the delivery leaves neither, and the retry of the event credits once and queues once', async () => {
    const { tenant, customer } = await sourceFed()
    const { ref } = await subscribe(tenant)
    const send = receiver(), invoiceId = nextId(), envelopeId = randomUUID()
    const name = `refuse_${tenant.replaceAll('-', '')}`
    await pool.query(`CREATE FUNCTION ${name}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'job_insert_refused'; END $$`)
    await pool.query(`CREATE TRIGGER ${name} BEFORE INSERT ON shared_jobs FOR EACH ROW WHEN (NEW.control_tenant_id='${tenant}') EXECUTE FUNCTION ${name}()`)
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      expect(await send(envelopeId, invoiceId, ref)).toMatchObject({ status: 503 })
    } finally {
      log.mockRestore()
      await pool.query(`DROP FUNCTION ${name}() CASCADE`)
    }
    expect(await credits(invoiceId)).toEqual([])
    expect(await grantedUnits(pool, customer)).toBe(0)
    expect(await jobs(tenant)).toEqual([])
    expect(await send(envelopeId, invoiceId, ref)).toEqual(RECEIVED)
    expect(await grantedUnits(pool, customer)).toBe(2 * PACK)
    expect(await deliverOnly(tenant)).toBe(2 * PACK)
  })

  it('a claim does not wait for the customer row a payment or a pack credit holds while it waits for the tenant lock', async () => {
    const { tenant, customer } = await sourceFed()
    const { ref } = await subscribe(tenant)
    await buy(ref)
    const holder = await pool.connect()
    try {
      await holder.query('BEGIN')
      await holder.query('SELECT 1 FROM customers WHERE id=$1 FOR UPDATE', [customer])
      expect(await deliverOnly(tenant)).toBe(PACK)
      await holder.query('COMMIT')
    } finally { holder.release() }
  })

  it('a pack bought before the customer is linked to the workspace is held, and is credited once when the link exists', async () => {
    const tenant = await seedTenant(pool)
    await applyRelease(tenant, 'billing_source')
    const customer = await customerOf(null)
    const { ref } = await subscribe(tenant)
    const invoiceId = await buy(ref)
    expect(await credits(invoiceId)).toMatchObject([{ state: 'held', cause: 'customer_missing', control_tenant_id: null }])
    expect(await transaction(pool, client => pushAiEntitlement(client, customer))).toBe(false)
    expect(await transaction(pool, client => pushAiIfStale(client, customer, {}))).toBe(false)
    expect(await jobs(tenant)).toEqual([])
    await pool.query('UPDATE customers SET tenant_id=$2 WHERE id=$1', [customer, tenant])
    await resolve(ref)
    await resolve(ref)
    expect(await grantedUnits(pool, customer)).toBe(PACK)
    expect(await deliverOnly(tenant)).toBe(PACK)
  })

  it('a suspended workspace is credited and receives its balance', async () => {
    const { tenant, customer } = await sourceFed()
    const { ref } = await subscribe(tenant)
    expect(await transaction(pool, client => writeSourceStatus(client, 'billing_source', tenant, { status: 'suspended', reason: 'non_payment' }))).toBe(true)
    await buy(ref)
    expect(await grantedUnits(pool, customer)).toBe(PACK)
    expect(await deliverOnly(tenant)).toBe(PACK)
  })

  it('an ended workspace is credited nothing, and a push that was queued for it is refused before it reaches the tenant', async () => {
    const { tenant, customer } = await sourceFed()
    const { ref, id } = await subscribe(tenant)
    await buy(ref)
    await pool.query("UPDATE billing_source_subscriptions SET snapshot=jsonb_set(snapshot,'{status}','\"ended\"') WHERE subscription_id=$1", [id])
    await transaction(pool, client => writeSourceStatus(client, 'billing_source', tenant, { status: 'ended' }))
    const late = await buy(ref)
    expect(await credits(late)).toMatchObject([{ state: 'held', cause: 'customer_unknown' }])
    expect(await grantedUnits(pool, customer)).toBe(PACK)
    const { handed, runner } = tenantRunner()
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    try { await expect(runSubscriptionReconfigure(pool, (await jobs(tenant))[0]!.id, runner)).rejects.toThrow('tenant_ended') } finally { log.mockRestore() }
    expect(handed).toEqual([])
    expect(await jobs(tenant)).toMatchObject([{ state: 'failed', journal: { error_code: 'tenant_ended' } }])
  })

  it('a workspace being deleted keeps the credit in the ledger of its customer and is pushed nothing', async () => {
    const { tenant, customer } = await sourceFed()
    const { ref } = await subscribe(tenant)
    await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
      VALUES($1,$2,'deleting',now(),'t',now(),'t',now(),now(),now(),now(),'{}'::jsonb,$3,'not_cancellable','no_subscription')`, [randomUUID(), customer, 'a'.repeat(64)])
    const invoiceId = await buy(ref)
    expect(await credits(invoiceId)).toMatchObject([{ state: 'credited', control_tenant_id: tenant }])
    expect(await grantedUnits(pool, customer)).toBe(PACK)
    expect(await jobs(tenant)).toEqual([])
  })

  /** Customer A's billing subscription points at the workspace customer B owns; the source feeds that workspace now. */
  async function strayed(ownsWorkspace: boolean) {
    const theirs = await seedTenant(pool, 'billing')
    const b = await customerOf(theirs)
    const own = ownsWorkspace ? await seedTenant(pool) : null
    const a = await customerOf(own)
    if (own) await applyRelease(own, 'billing_source')
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,'active')", [randomUUID(), a, theirs])
    await transaction(pool, client => switchSource(client, { tenantId: theirs, to: 'billing_source', actor: 'tester', reason: 'stray subscription test' }))
    await applyRelease(theirs, 'billing_source')
    return { a, own, b, theirs }
  }

  it('a stray billing subscription of one customer never sends its balance to the workspace of another', async () => {
    const { a, own, b, theirs } = await strayed(true)
    await buy((await subscribe(own!)).ref, 5)
    expect(await grantedUnits(pool, a)).toBe(5 * PACK)
    expect(await grantedUnits(pool, b)).toBe(0)
    expect(await jobs(theirs)).toEqual([])
    expect(await deliverOnly(own!)).toBe(5 * PACK)

    await buy((await subscribe(theirs)).ref, 2)
    expect(await grantedUnits(pool, a)).toBe(5 * PACK)
    expect(await grantedUnits(pool, b)).toBe(2 * PACK)
    expect(await deliverOnly(theirs)).toBe(2 * PACK)
    // The sweep of the workspace compares with its owner's ledger too: what it holds is right, so nothing is queued.
    const { rows: [binding] } = await pool.query('SELECT database_name,registry_revision FROM shared_registry_bindings WHERE control_tenant_id=$1', [theirs])
    const log = vi.fn()
    expect(await sweepAi(pool, { tenant_id: theirs, ...binding }, await liveAiFeatures(pool, b), log)).toBe(false)
    expect(log).not.toHaveBeenCalled()
    expect(await jobs(theirs)).toHaveLength(1)
  })

  it('a customer without a workspace pushes nothing, even when its billing subscription names one', async () => {
    const { a, theirs } = await strayed(false)
    expect(await transaction(pool, client => pushAiEntitlement(client, a))).toBe(false)
    expect(await transaction(pool, client => pushAiIfStale(client, a, {}))).toBe(false)
    expect(await jobs(theirs)).toEqual([])
  })

  it('a changed allowance reaches the workspace of both kinds of customer, each with its own ledger, and no workspace without an applied release', async () => {
    const source = await sourceFed(), billing = await billingFed(), unapplied = await billingFed(false)
    const undelivered = await seedTenant(pool)
    await customerOf(undelivered)
    await buy((await subscribe(source.tenant)).ref)
    expect(await deliverOnly(source.tenant)).toBe(PACK)
    const before = await aiBillingSettings(pool)
    const change = (trial_allowance_minor: number) => setAiBillingSettings(pool, { trial_allowance_minor, reason: 'By tenant allowance', operator: 'tester' })
    try {
      const { pushed_tenants } = await change(before.trial_allowance_minor + 500)
      expect(pushed_tenants).toBeGreaterThanOrEqual(2)
      for (const [workspace, balance] of [[source, PACK], [billing, 0]] as const) {
        const push = (await jobs(workspace.tenant)).filter(job => job.state === 'queued')
        expect(push).toHaveLength(1)
        const { handed, runner } = tenantRunner()
        await expect(runSubscriptionReconfigure(pool, push[0]!.id, runner)).resolves.toMatchObject({ state: 'verified' })
        const live = await liveAiFeatures(pool, workspace.customer)
        expect(live['ai.balance.granted']).toBe(balance)
        expect(handed[0]!.authority.entitlement.features).toMatchObject(live)
      }
      expect(await jobs(unapplied.tenant)).toEqual([])
      expect(await jobs(undelivered)).toEqual([])
    } finally { await change(before.trial_allowance_minor) }
  })
})
