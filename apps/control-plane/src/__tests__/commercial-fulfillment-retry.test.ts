import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { url, setup, client, seedAgreement, seedCharge } from './commercial-helpers.js'
import { failEnqueueTerminally, failFulfillment, failFulfillmentOn, processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { recoverPaidFulfillment } from '../commercial/paid-fulfillment-recovery.js'
import { completeOutbox, deferOutbox, failOutbox } from '../commercial/outbox.js'
import { allAttentionItems, attention } from '../commercial/attention.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { processRefundOutbox } from '../commercial/settlements.js'
import { onboardSharedTenant } from '../shared/onboarding.js'

// The real onboarding runs in every test; one test below replaces it for its own enrollment request.
vi.mock('../shared/onboarding.js', async original => {
  const actual = await original<typeof import('../shared/onboarding.js')>()
  return { ...actual, onboardSharedTenant: vi.fn(actual.onboardSharedTenant) }
})

const suite = url ? describe : describe.skip
suite('fulfillment enqueue retry on scratch PostgreSQL', () => {
  const pool = new Pool({ connectionString: url, max: 8 })
  // No shared runtime configuration: onboarding refuses with shared_adapter_unavailable (transient).
  const enrollment = { config: {} as any }
  let release: string
  beforeAll(async () => {
    const { version } = await setup(pool)
    release = (await client(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Retry regression' })).body.id
  })
  afterAll(async () => { await pool.end() })

  async function seed(opts: { payment?: string; catalogRelease?: string; invoice?: boolean } = {}) {
    const customer = randomUUID(), subscription = randomUUID(), target = randomUUID(), order = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [customer, 'Retry customer', 'Admin', `${customer}@example.test`])
    await pool.query('INSERT INTO subscriptions(id,customer_id) VALUES($1,$2)', [subscription, customer])
    const entitlement = { catalog_release_id: opts.catalogRelease ?? release, modules: ['liwan_core'], features: {}, digest: 'a'.repeat(64), compiler_version: 1 }
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id,agreement_id) VALUES($1,$2,1,$3,$4,$5)', [target, subscription, { entitlement, period_end: '2027-01-01' }, await seedCharge(pool, subscription), await seedAgreement(pool, subscription)])
    await pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [subscription, target])
    await pool.query("INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'new',$4,$5,$6,'queued',$7,'test',100,'SAR',2)", [order, customer, subscription, await seedCharge(pool, subscription), target, opts.payment ?? 'paid', randomUUID()])
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key) VALUES($1,'fulfillment.enqueue',$2,$3)", [randomUUID(), order, target])
    if (opts.invoice !== false) await pool.query("INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end) VALUES($1,$2,$3,$4,'initial','paid','SAR',2,100,15,115,'2026-01-01','2027-01-01')", [randomUUID(), customer, subscription, order])
    return { customer, subscription, order, target }
  }
  /** A tenant whose onboarding is in this stage, with its shared job in this state: the readiness quarantine writes the
   * onboarding row and the tenant status, and never the verified job whose receipt is immutable. */
  async function onboarded(s: { customer: string; subscription: string }, stage: string, jobState: string, error: string | null = null) {
    const tenantId = randomUUID(), hex = tenantId.replaceAll('-', ''), slug = `t${hex.slice(0, 20)}`, name = `Onboarding ${hex.slice(0, 6)}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,$2,'saas','shared_managed',$3,true,'provisioning')", [tenantId, name, `inv-${tenantId}`])
    await pool.query('UPDATE customers SET tenant_id=$2 WHERE id=$1', [s.customer, tenantId])
    await pool.query('UPDATE subscriptions SET tenant_id=$2,revision=revision+1 WHERE id=$1', [s.subscription, tenantId])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,false,1)', [tenantId, slug, `${slug}.h.test`, `liwan_scratch_${hex}`])
    const jobId = randomUUID(), digest = 'a'.repeat(64)
    await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state) VALUES($1,$2,'provision',$3,$4,'fulfillment-test',7,'fixture',$5)", [jobId, tenantId, { operation: 'provision' }, digest, jobState])
    await pool.query(`INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,job_id,job_digest,stage,error_code)
      VALUES($1,$1,'fulfillment-test',7,$2,'A','a@b.test',$3,$4,$5,$6,$7,$8,$9)`, [tenantId, digest, `${slug}.h.test`, slug, `liwan_scratch_${hex}`, jobId, digest, stage, error])
    return { tenantId, name }
  }
  // The outbox is shared by every suite on this database: claim the whole backlog so each test reaches its own order.
  const run = () => processFulfillmentOutbox(pool, { limit: 1000, enrollment })
  // The fulfillment row only: a failed order also gets a `reconcile.refund` row, and an unordered read may return either (heap or index order depends on table statistics).
  const row = async (order: string) => (await pool.query("SELECT status,attempts,next_attempt_at > now() AS waiting,payload FROM commercial_outbox WHERE aggregate_id=$1 AND kind='fulfillment.enqueue' ORDER BY created_at,id", [order])).rows[0]
  const orderState = async (order: string) => (await pool.query('SELECT fulfillment_state FROM orders WHERE id=$1', [order])).rows[0].fulfillment_state
  const notes = async (order: string) => (await pool.query("SELECT a.status FROM invoice_adjustments a JOIN invoices i ON i.id=a.invoice_id WHERE i.order_id=$1 AND a.kind='credit_note'", [order])).rows
  const invoiceStatus = async (order: string) => (await pool.query('SELECT status FROM invoices WHERE order_id=$1', [order])).rows[0].status

  it('defers a transient error with backoff and picks the row up again only when due', async () => {
    const s = await seed()
    expect(await run()).toContainEqual({ order_id: s.order, reason: 'shared_adapter_unavailable' })
    expect(await row(s.order)).toMatchObject({ status: 'pending', attempts: 1, waiting: true, payload: { error: 'shared_adapter_unavailable' } })
    expect(await run()).not.toContainEqual(expect.objectContaining({ order_id: s.order }))
    expect((await row(s.order)).attempts).toBe(1)
    await pool.query("UPDATE commercial_outbox SET next_attempt_at=now() WHERE aggregate_id=$1", [s.order])
    expect(await run()).toContainEqual({ order_id: s.order, reason: 'shared_adapter_unavailable' })
    expect(await row(s.order)).toMatchObject({ status: 'pending', attempts: 2, waiting: true })
    expect(await orderState(s.order)).toBe('queued')
    expect(await notes(s.order)).toHaveLength(0)
  })

  it('caps the backoff at 60 minutes', async () => {
    const s = await seed({ invoice: false })
    await pool.query('UPDATE commercial_outbox SET attempts=8 WHERE aggregate_id=$1', [s.order])
    const id = (await pool.query('SELECT id FROM commercial_outbox WHERE aggregate_id=$1', [s.order])).rows[0].id
    await deferOutbox(pool, id, 'x')
    const wait = (await pool.query("SELECT extract(epoch FROM next_attempt_at - now())/60 AS minutes FROM commercial_outbox WHERE id=$1", [id])).rows[0].minutes
    expect(Number(wait)).toBeGreaterThan(59); expect(Number(wait)).toBeLessThanOrEqual(60)
  })

  it('keeps a paid order that opens a workspace after the last transient attempt, and refunds it with one pending credit note when its window closes', async () => {
    const s = await seed()
    await pool.query('UPDATE commercial_outbox SET attempts=9 WHERE aggregate_id=$1', [s.order])
    await run()
    expect(await orderState(s.order)).toBe('failed')
    // Inside the 72 hours from its payment it is not given up: nothing is credited, and the next retry waits for its turn.
    await recoverPaidFulfillment(pool)
    expect([await invoiceStatus(s.order), await notes(s.order)]).toEqual(['paid', []])
    await pool.query("UPDATE invoices SET paid_at=now()-interval '73 hours' WHERE order_id=$1", [s.order])
    await pool.query("UPDATE orders SET fulfillment_state='failed',fulfillment_retry_at=now()-interval '1 minute' WHERE id=$1", [s.order])
    await recoverPaidFulfillment(pool)
    expect(await invoiceStatus(s.order)).toBe('credit_pending')
    expect(await notes(s.order)).toEqual([{ status: 'pending' }])
    expect(await row(s.order)).toMatchObject({ status: 'failed', payload: { error: 'retries_exhausted: shared_adapter_unavailable' } })
  })

  it('fails a permanent error at once with a credit note', async () => {
    const s = await seed({ catalogRelease: randomUUID() })
    expect(await run()).toContainEqual({ order_id: s.order, reason: 'enrollment_base_catalog_missing' })
    expect(await orderState(s.order)).toBe('failed')
    await recoverPaidFulfillment(pool)
    expect(await invoiceStatus(s.order)).toBe('credit_pending')
    expect(await notes(s.order)).toHaveLength(1)
    expect(await row(s.order)).toMatchObject({ status: 'failed', attempts: 0 })
  })

  it('retries a first trial order with the paid backoff, then hourly for 72 hours, and never cancels it', async () => {
    const s = await seed({ payment: 'not_required', invoice: false })
    const stalled = async () => (await attention(pool, false)).counts.stalled
    const stalledBefore = await stalled()
    await pool.query('UPDATE commercial_outbox SET attempts=9 WHERE aggregate_id=$1', [s.order])
    await run()
    expect(await orderState(s.order)).toBe('failed')
    expect(await stalled()).toBe(stalledBefore + 1)
    const retries = async () => (await pool.query("SELECT dedupe_key FROM commercial_outbox WHERE aggregate_id=$1 AND dedupe_key LIKE 'retry:%' ORDER BY dedupe_key", [s.order])).rows.map(r => r.dedupe_key)
    expect(await retries()).toEqual([])
    // Not due yet: the first retry waits five minutes.
    await recoverPaidFulfillment(pool, new Date())
    expect(await retries()).toEqual([])
    await recoverPaidFulfillment(pool, new Date(Date.now() + 6 * 60_000))
    expect(await retries()).toEqual(['retry:1'])
    expect(await orderState(s.order)).not.toBe('failed')
    // The retry fails the same way, twice more, then the order stays failed and visible instead of being cancelled.
    for (const [n, minutes] of [[2, 20], [3, 90]] as const) {
      await pool.query("UPDATE commercial_outbox SET attempts=9 WHERE aggregate_id=$1 AND dedupe_key=$2", [s.order, `retry:${n - 1}`])
      await run()
      await recoverPaidFulfillment(pool, new Date(Date.now() + minutes * 60_000))
      expect(await retries()).toHaveLength(n)
    }
    // After the backoff it keeps retrying hourly: not due before the hour, one retry each time it is.
    const failRetry = async (n: number) => { await pool.query('UPDATE commercial_outbox SET attempts=9 WHERE aggregate_id=$1 AND dedupe_key=$2', [s.order, `retry:${n}`]); await run() }
    await failRetry(3)
    await recoverPaidFulfillment(pool, new Date(Date.now() + 30 * 60_000))
    expect(await retries()).toHaveLength(3)
    await recoverPaidFulfillment(pool, new Date(Date.now() + 61 * 60_000))
    expect(await retries()).toHaveLength(4)
    await failRetry(4)
    await recoverPaidFulfillment(pool, new Date(Date.now() + 61 * 60_000))
    expect(await retries()).toHaveLength(5)
    // Past 72 hours from the order's creation it stops: failed, not cancelled, in the vendor's list.
    await pool.query("UPDATE orders SET created_at=now()-interval '73 hours' WHERE id=$1", [s.order])
    await failRetry(5)
    await recoverPaidFulfillment(pool, new Date(Date.now() + 200 * 60_000))
    expect(await retries()).toHaveLength(5)
    expect((await pool.query('SELECT fulfillment_state,cancelled FROM orders WHERE id=$1', [s.order])).rows[0]).toEqual({ fulfillment_state: 'failed', cancelled: false })
    expect((await pool.query('SELECT target_revision_id FROM subscriptions WHERE id=$1', [s.subscription])).rows[0].target_revision_id).toBe(s.target)
    // Out of retries, it is still the vendor's stalled activation to look at.
    expect(await stalled()).toBe(stalledBefore + 1)
  })

  it('leaves an unreleased order alone and creates no credit note', async () => {
    const s = await seed({ payment: 'awaiting_payment' })
    expect(await run()).toContainEqual({ order_id: s.order, reason: 'order_not_released' })
    expect(await row(s.order)).toMatchObject({ status: 'failed' })
    expect(await orderState(s.order)).toBe('queued')
    expect(await notes(s.order)).toHaveLength(0)
  })

  // Onboarding refuses this order's enrollment request with a taken slug; every other order reaches the real onboarding.
  async function runWithTakenSlug(customer: string) {
    const request = randomUUID()
    await pool.query('UPDATE customers SET enrollment_request_id=$2 WHERE id=$1', [customer, request])
    const actual = vi.mocked(onboardSharedTenant).getMockImplementation()!
    vi.mocked(onboardSharedTenant).mockImplementation(async (...args) => {
      if ((args[3] as { request_id: string }).request_id === request) throw Error('workspace_slug_unavailable')
      return actual(...args)
    })
    try { return await run() } finally { vi.mocked(onboardSharedTenant).mockImplementation(actual) }
  }
  const retryRows = async (order: string) => (await pool.query("SELECT 1 FROM commercial_outbox WHERE aggregate_id=$1 AND dedupe_key LIKE 'retry:%'", [order])).rowCount

  it('refunds a paid order whose workspace slug is taken exactly once, with no retry', async () => {
    const s = await seed()
    // The order was paid by a real payment held inside the simulator, so the refund worker can look it up and return it.
    const attempt = randomUUID(), adapter = new SimulatorAdapter()
    const invoice = (await pool.query('SELECT id,total_minor FROM invoices WHERE order_id=$1', [s.order])).rows[0]
    const total = Number(invoice.total_minor)
    const created = await adapter.createAttempt({ attempt_id: attempt, order_id: s.order, amount: { minor: total, currency: 'SAR', exponent: 2 },
      description: 'x', success_url: '', back_url: '', callback_url: '' })
    adapter.settle(created.provider_ref)
    await pool.query(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,provider_ref,amount_minor,currency,exponent,status,succeeded_at,kind)
      VALUES($1,$2,$3,'simulator','simulator',$4,$5,'SAR',2,'succeeded',now(),'hosted_invoice')`, [attempt, s.order, invoice.id, created.provider_ref, total])
    await pool.query('UPDATE orders SET paid_attempt_id=$2 WHERE id=$1', [s.order, attempt])
    const paymentId = created.provider_ref.replace('sim_inv_', 'sim_pay_')
    const refund = vi.spyOn(adapter, 'refund')

    expect(await runWithTakenSlug(s.customer)).toContainEqual({ order_id: s.order, reason: 'workspace_slug_unavailable' })
    expect(await orderState(s.order)).toBe('failed')
    expect(await row(s.order)).toMatchObject({ status: 'failed', attempts: 0 })
    // Recovery and the refund worker each run twice: the second pass of either must find nothing left to do.
    for (let pass = 0; pass < 2; pass++) {
      await recoverPaidFulfillment(pool, new Date(Date.now() + 120 * 60_000))
      await pool.query("UPDATE commercial_outbox SET next_attempt_at=now() WHERE aggregate_id=$1 AND kind='reconcile.refund'", [s.order])
      await processRefundOutbox(pool, adapter)
    }
    expect(await retryRows(s.order)).toBe(0)
    expect((await pool.query('SELECT fulfillment_state,cancelled,payment_state FROM orders WHERE id=$1', [s.order])).rows[0])
      .toEqual({ fulfillment_state: 'failed', cancelled: true, payment_state: 'refunded' })
    expect((await pool.query("SELECT status FROM commercial_outbox WHERE aggregate_id=$1 AND kind='reconcile.refund'", [s.order])).rows).toEqual([{ status: 'done' }])
    expect(refund.mock.calls.filter(([payment]) => payment === paymentId)).toHaveLength(1)
    // The provider's own cumulative figure: the payment was returned whole, once.
    expect(await adapter.lookupAttempt(created.provider_ref)).toMatchObject({ status: 'refunded', refunded: { minor: total } })
    expect((await pool.query(`SELECT a.status,a.amount_minor::int AS amount_minor,a.refund_reference FROM invoice_adjustments a
      WHERE a.invoice_id=$1 AND a.kind='credit_note'`, [invoice.id])).rows).toEqual([{ status: 'refunded', amount_minor: total, refund_reference: paymentId }])
  })

  it('leaves a first trial whose workspace slug is taken stalled for the vendor, with no retry', async () => {
    const s = await seed({ payment: 'not_required', invoice: false })
    const stalled = async () => (await attention(pool, false)).counts.stalled
    const stalledBefore = await stalled()
    expect(await runWithTakenSlug(s.customer)).toContainEqual({ order_id: s.order, reason: 'workspace_slug_unavailable' })
    // Well past every backoff step: a retryable failure would have been queued again by now.
    await recoverPaidFulfillment(pool, new Date(Date.now() + 120 * 60_000))
    expect(await retryRows(s.order)).toBe(0)
    expect((await pool.query('SELECT fulfillment_state,cancelled FROM orders WHERE id=$1', [s.order])).rows[0]).toEqual({ fulfillment_state: 'failed', cancelled: false })
    expect(await stalled()).toBe(stalledBefore + 1)
  })

  it('fails a paid order whose onboarding is quarantined instead of waiting on it forever', async () => {
    const s = await seed()
    const { tenantId, name } = await onboarded(s, 'needs_intervention', 'verified', 'readiness_recheck_failed')
    // The quarantine is on the onboarding and the tenant, never on the verified job: waiting would never finish.
    expect(await run()).toContainEqual({ order_id: s.order, reason: 'provision_needs_intervention' })
    expect(await orderState(s.order)).toBe('needs_intervention')
    expect(await row(s.order)).toMatchObject({ status: 'failed', payload: { error: 'provision_needs_intervention' } })
    // The operator reads the parked workspace by name and the stored reason, uncapped.
    expect((await allAttentionItems(pool)).filter(item => item.tenant_id === tenantId))
      .toContainEqual(expect.objectContaining({ kind: 'onboarding_needs_intervention', customer_id: s.customer, name, detail: 'readiness_recheck_failed' }))
  })

  it('keeps waiting on an onboarding that is still in progress', async () => {
    const s = await seed()
    await onboarded(s, 'verifying', 'queued')
    expect(await run()).toContainEqual({ order_id: s.order, reason: 'enrollment_pending' })
    expect(await orderState(s.order)).toBe('queued')
    expect(await row(s.order)).toMatchObject({ status: 'pending' })
  })

  it('keeps a first trial parked while its onboarding is quarantined, and rejoins the retries once it is repaired', async () => {
    const s = await seed({ payment: 'not_required', invoice: false })
    const { tenantId } = await onboarded(s, 'needs_intervention', 'verified', 'readiness_recheck_failed')
    await pool.query("UPDATE orders SET fulfillment_state='needs_intervention',fulfillment_failure_code='provision_needs_intervention',fulfillment_retry_at=now() WHERE id=$1", [s.order])
    await recoverPaidFulfillment(pool, new Date())
    expect(await retryRows(s.order)).toBe(0)
    // The vendor repaired the onboarding: the order rejoins the retries without a manual re-queue once its deferral passes.
    await pool.query("UPDATE shared_onboardings SET stage='verifying',error_code=NULL WHERE control_tenant_id=$1", [tenantId])
    await recoverPaidFulfillment(pool, new Date(Date.now() + 20 * 60_000))
    expect(await retryRows(s.order)).toBe(1)
  })

  it('sends a stale target to needs_intervention without a credit note', async () => {
    const s = await seed()
    await pool.query('UPDATE subscriptions SET target_revision_id=NULL,revision=revision+1 WHERE id=$1', [s.subscription])
    expect(await run()).toContainEqual({ order_id: s.order, reason: 'stale_target' })
    expect(await orderState(s.order)).toBe('needs_intervention')
    expect(await invoiceStatus(s.order)).toBe('paid')
    expect(await notes(s.order)).toHaveLength(0)
    expect(await row(s.order)).toMatchObject({ status: 'failed' })
  })

  it('gives one credit note when the terminal step runs twice', async () => {
    const s = await seed()
    await failFulfillment(pool, { order_id: s.order, code: 'idempotency_conflict' })
    await failFulfillment(pool, { order_id: s.order, code: 'idempotency_conflict' })
    await recoverPaidFulfillment(pool)
    expect(await notes(s.order)).toHaveLength(1)
    // An order already in needs_intervention is left as it is instead of throwing.
    const t = await seed()
    await failFulfillment(pool, { order_id: t.order, code: 'stale_target' })
    await failFulfillment(pool, { order_id: t.order, code: 'stale_target' })
    expect(await orderState(t.order)).toBe('needs_intervention')
  })

  it('never enqueues work for a finished order and never reopens a finished row', async () => {
    const s = await seed()
    await pool.query("UPDATE orders SET fulfillment_state='failed' WHERE id=$1", [s.order])
    expect(await run()).toContainEqual({ order_id: s.order, reason: 'order_failed' })
    expect(await row(s.order)).toMatchObject({ status: 'failed' })
    expect((await pool.query('SELECT enrollment_request_id FROM customers WHERE id=$1', [s.customer])).rows[0].enrollment_request_id).toBeNull()

    const d = await seed({ invoice: false })
    const id = (await pool.query('SELECT id FROM commercial_outbox WHERE aggregate_id=$1', [d.order])).rows[0].id
    await completeOutbox(pool, id)
    await failOutbox(pool, id, 'late'); await deferOutbox(pool, id, 'late'); await completeOutbox(pool, id)
    expect(await row(d.order)).toMatchObject({ status: 'done', attempts: 0 })
  })

  it('migration 028 re-queues failed enqueue rows of orders that still wait', async () => {
    const waiting = await seed({ invoice: false }), done = await seed({ invoice: false })
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1", [done.order])
    await pool.query("UPDATE commercial_outbox SET status='failed',processed_at=now(),attempts=3 WHERE aggregate_id = ANY($1)", [[waiting.order, done.order]])
    const sql = (await import('node:fs/promises')).readFile(new URL('../migrations/schema_028.sql', import.meta.url), 'utf8')
    const requeue = (await sql).slice((await sql).indexOf('UPDATE commercial_outbox'))
    await pool.query(requeue)
    expect(await row(waiting.order)).toMatchObject({ status: 'pending', attempts: 0, waiting: false })
    expect(await row(done.order)).toMatchObject({ status: 'failed', attempts: 3 })
  })

  it('two workers holding the same expired claim give one terminal failure', async () => {
    const s = await seed({ catalogRelease: randomUUID() })
    const claimed = (await pool.query('SELECT * FROM commercial_outbox WHERE aggregate_id=$1', [s.order])).rows[0]
    // Both workers hold the same row, as after a lease expiry; only the row lock can pick one outcome.
    const sameClaim = { connect: pool.connect.bind(pool), query: (sql: string, params?: unknown[]) => /^\s*WITH due AS/.test(sql) ? Promise.resolve({ rows: [claimed] }) : pool.query(sql, params as any[]) } as unknown as Pool
    await Promise.all([processFulfillmentOutbox(sameClaim, { enrollment }), processFulfillmentOutbox(sameClaim, { enrollment })])
    expect(await orderState(s.order)).toBe('failed')
    await recoverPaidFulfillment(pool)
    expect(await notes(s.order)).toHaveLength(1)
    expect(await row(s.order)).toMatchObject({ status: 'failed' })
    expect((await pool.query("SELECT count(*)::int AS n FROM shared_jobs j JOIN subscriptions s ON s.tenant_id=j.control_tenant_id WHERE s.id=$1", [s.subscription])).rows[0].n).toBe(0)
  })

  it('the terminal step from two connections gives one credit note and no job', async () => {
    const s = await seed()
    const outbox = (await pool.query('SELECT * FROM commercial_outbox WHERE aggregate_id=$1', [s.order])).rows[0]
    const a = await pool.connect()
    try {
      // Connection A is inside its terminal transaction when B starts.
      await a.query('BEGIN')
      expect((await a.query("SELECT id FROM commercial_outbox WHERE id=$1 AND status='pending' FOR UPDATE", [outbox.id])).rowCount).toBe(1)
      await failFulfillmentOn(a, { order_id: s.order, code: 'idempotency_conflict' })
      await failOutbox(a, outbox.id, 'idempotency_conflict')
      const b = failEnqueueTerminally(pool, outbox, 'idempotency_conflict')
      const blocked = await Promise.race([b.then(() => 'finished'), new Promise(r => setTimeout(() => r('waiting'), 300))])
      expect(blocked).toBe('waiting')
      await a.query('COMMIT')
      await b
    } finally { a.release() }
    await recoverPaidFulfillment(pool)
    expect(await notes(s.order)).toHaveLength(1)
    expect(await orderState(s.order)).toBe('failed')
    expect(await row(s.order)).toMatchObject({ status: 'failed' })
    expect((await pool.query('SELECT count(*)::int AS n FROM fulfillment_effects WHERE order_id=$1', [s.order])).rows[0].n).toBe(0)
  })

  it('records the cause when failure handling itself fails, and keeps the row pending', async () => {
    const s = await seed({ catalogRelease: randomUUID() })
    // A refund lands between the attempt and the terminal step: the order is no longer fulfillable.
    const claimed = (await pool.query('SELECT * FROM commercial_outbox WHERE aggregate_id=$1', [s.order])).rows[0]
    const refund = {
      query: (sql: string, params?: unknown[]) => /^\s*WITH due AS/.test(sql) ? Promise.resolve({ rows: [claimed] }) : pool.query(sql, params as any[]),
      connect: async () => {
        const c = await pool.connect(), original = c.query, release = c.release
        c.query = (async (sql: any, params: any) => {
          if (typeof sql === 'string' && /commercial_outbox WHERE id=\$1 AND status='pending' FOR UPDATE/.test(sql)) await pool.query("UPDATE orders SET payment_state='refund_pending' WHERE id=$1", [s.order])
          return (original as any).call(c, sql, params)
        }) as any
        c.release = ((e?: any) => { c.query = original; c.release = release; return release.call(c, e) }) as any
        return c
      },
    } as unknown as Pool
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      expect(await processFulfillmentOutbox(refund, { enrollment })).toContainEqual({ order_id: s.order, reason: expect.any(String) })
      expect(logged).toHaveBeenCalledWith(expect.stringContaining('failure handling failed'), expect.any(String), expect.stringContaining('enrollment_base_catalog_missing'))
    } finally { logged.mockRestore() }
    const r = await row(s.order)
    expect(r.status).toBe('pending')
    expect(String(r.payload.error)).toMatch(/^failure_handling_failed: enrollment_base_catalog_missing; .*invalid_order_transition/)
  })
})
