import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import type { SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { recoverPaidFulfillment, scheduleFulfillmentRecovery } from '../commercial/paid-fulfillment-recovery.js'
import { refundCreditNote } from '../commercial/settlements.js'
import { transaction } from '../db.js'
import { enqueueReconfigureJob } from '../shared/job-store.js'
import { setup, url, seedAgreement, seedCharge } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
const cutoff = '2026-11-19T09:00:00.000Z'
const beforeCutoff = '2026-11-18T09:00:00.000Z'
const recoveryTime = new Date('2030-01-01T00:00:00Z')
const policy = (digest: string) => ({ modules: ['liwan_core'], features: { 'users.limit': 3, 'storage.limit_mb': 0, 'branches.extra_limit': 0 }, digest, compiler_version: 1 })

suite('recovery of a delivery in or after a trial, on the binding it was made for', () => {
  const pool = new Pool({ connectionString: url })
  beforeAll(async () => { await setup(pool) })
  afterAll(async () => { await pool.end() })

  async function fixture() {
    const tenant = randomUUID(), customer = randomUUID(), subscription = randomUUID(), applied = randomUUID()
    const tenantId = 't' + tenant.replaceAll('-', '')
    const database = 'liwan_scratch_' + tenant.replaceAll('-', '')
    const host = tenantId + '.test'
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Trial recovery','saas','shared_managed',$2,true)", [tenant, tenantId])
    await pool.query("INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)", [tenant, tenantId, host, database])
    await pool.query("INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,'Trial recovery',$2,'Manager',$3)", [customer, tenant, customer + '@example.test'])
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state,trial_ends_at) VALUES($1,$2,$3,'trialing',$4)", [subscription, customer, tenant, cutoff])
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id,agreement_id) VALUES($1,$2,1,$3,$4,$5)', [applied, subscription, { entitlement: policy('a'.repeat(64)) }, await seedCharge(pool, subscription), await seedAgreement(pool, subscription)])
    await pool.query('UPDATE subscriptions SET applied_revision_id=$2,revision=revision+1 WHERE id=$1', [subscription, applied])
    return { tenant, customer, subscription, applied, binding: { tenantId, database, filestore: database, registryRevision: 1 }, host }
  }
  type Fixture = Awaited<ReturnType<typeof fixture>>

  async function order(f: Fixture, options: {
    prefix: string; revision: number; digit: string; paid?: boolean; journal?: 'possible'|'prewrite'; branch?: boolean; provider?: string
  }) {
    const orderId = randomUUID(), target = randomUUID(), operation = randomUUID(), quote = randomUUID()
    const entitlement = policy(options.digit.repeat(64))
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id,agreement_id) VALUES($1,$2,$3,$4,$5,$6)', [target, f.subscription, options.revision, { entitlement }, await seedCharge(pool, f.subscription, quote), await seedAgreement(pool, f.subscription)])
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,expected_applied_revision_id,
      payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent,created_at,
      fulfillment_retries,fulfillment_failure_code) VALUES($1,$2,$3,'change',$4,$5,$6,$7,$8,$9,'fixture',$10,'SAR',2,$11,3,$12)`,
    [orderId, f.customer, f.subscription, await seedCharge(pool, f.subscription, quote), target, f.applied, options.paid ? 'paid' : 'not_required',
      options.journal ? 'needs_intervention' : 'queued', `${options.prefix}:${f.subscription}:${options.revision}`,
      options.paid ? 100 : 0, beforeCutoff, options.journal === 'prewrite' ? 'tenant_binding_mismatch' : 'observed_mismatch'])
    const job: SharedReconfigureJob = {
      schemaVersion: 1, operation: 'reconfigure', requestId: operation, controlTenantId: f.tenant, host: f.host, binding: f.binding,
      authority: {
        order_id: orderId, operation_id: operation, previous_revision_id: f.applied, target_revision_id: target, entitlement,
        branches: { apply: [], archive: options.branch ? [randomUUID()] : [] },
        trial_ends_at: null,
      },
    }
    const queued = await transaction(pool, tx => enqueueReconfigureJob(tx, job))
    await pool.query('INSERT INTO fulfillment_effects(id,order_id,job_id,operation_id) VALUES($1,$2,$3,$4)', [randomUUID(), orderId, queued.id, operation])
    if (options.journal) await pool.query("UPDATE shared_jobs SET state='needs_intervention',journal=$2 WHERE id=$1", [queued.id,
      { stage: 'needs_intervention', operation_id: operation, may_have_written: options.journal === 'possible',
        error_code: options.journal === 'possible' ? 'observed_mismatch' : 'tenant_binding_mismatch' }])
    if (options.paid) {
      const invoice = randomUUID(), attempt = randomUUID()
      await pool.query("INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end) VALUES($1,$2,$3,$4,'change','paid','SAR',2,100,0,100,'2026-11-01','2026-12-01')", [invoice, f.customer, f.subscription, orderId])
      await pool.query("INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,amount_minor,currency,exponent,status,kind) VALUES($1,$2,$3,$4,$5,100,'SAR',2,'succeeded',CASE WHEN $4::text='bank_transfer' THEN 'bank_transfer' ELSE 'hosted_invoice' END)", [attempt, orderId, invoice, options.provider ?? 'simulator', options.provider ? 'live' : 'simulator'])
      await pool.query('UPDATE orders SET paid_attempt_id=$2 WHERE id=$1', [orderId, attempt])
    }
    return { orderId, target, job, jobId: queued.id }
  }

  const target = (f: Fixture, id: string) => pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [f.subscription, id])
  const state = async (id: string) => (await pool.query('SELECT * FROM orders WHERE id=$1', [id])).rows[0]

  it('keeps a possibly written paid trial policy change fenced instead of refunding the revision Odoo may hold', async () => {
    const f = await fixture()
    const b = await order(f, { prefix: 'paid-trial-change', revision: 2, digit: 'b', paid: true, journal: 'possible' })
    await target(f, b.target)
    await recoverPaidFulfillment(pool, recoveryTime)
    expect(await state(b.orderId)).toMatchObject({ payment_state: 'paid', cancelled: false, fulfillment_state: 'queued' })
    expect((await pool.query('SELECT job_id FROM fulfillment_effects WHERE order_id=$1', [b.orderId])).rows[0].job_id).toBe(b.jobId)
    expect((await pool.query('SELECT target_revision_id FROM subscriptions WHERE id=$1', [f.subscription])).rows[0].target_revision_id).toBe(b.target)
    expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE aggregate_id=$1 AND kind='reconcile.refund'", [b.orderId])).rowCount).toBe(0)
  })

  it('keeps a possibly written branch order paid and retries only the same effect on its healthy binding', async () => {
    const f = await fixture()
    const b = await order(f, { prefix: 'paid-branches', revision: 2, digit: 'b', paid: true, journal: 'possible', branch: true })
    await target(f, b.target)
    await recoverPaidFulfillment(pool, recoveryTime)
    expect(await state(b.orderId)).toMatchObject({ payment_state: 'paid', cancelled: false, fulfillment_state: 'queued' })
    expect((await pool.query('SELECT job_id,operation_id FROM fulfillment_effects WHERE order_id=$1', [b.orderId])).rows[0])
      .toMatchObject({ job_id: b.jobId, operation_id: b.job.authority.operation_id })
    expect((await pool.query('SELECT target_revision_id FROM subscriptions WHERE id=$1', [f.subscription])).rows[0].target_revision_id).toBe(b.target)
    expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE aggregate_id=$1 AND kind='reconcile.refund'", [b.orderId])).rowCount).toBe(0)
  })

  it('fences a possible write on a stale binding without requeueing or refunding it', async () => {
    const f = await fixture()
    const b = await order(f, { prefix: 'paid-branches', revision: 2, digit: 'b', paid: true, journal: 'possible', branch: true })
    await target(f, b.target)
    await pool.query('UPDATE shared_registry_bindings SET registry_revision=2 WHERE control_tenant_id=$1', [f.tenant])
    await recoverPaidFulfillment(pool, recoveryTime)
    expect(await state(b.orderId)).toMatchObject({ payment_state: 'paid', cancelled: false, fulfillment_state: 'needs_intervention' })
    expect((await pool.query('SELECT state FROM shared_jobs WHERE id=$1', [b.jobId])).rows[0].state).toBe('needs_intervention')
    expect((await pool.query('SELECT target_revision_id FROM subscriptions WHERE id=$1', [f.subscription])).rows[0].target_revision_id).toBe(b.target)
    expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE aggregate_id=$1 AND kind='reconcile.refund'", [b.orderId])).rowCount).toBe(0)
  })

  it('lets an operator settle a bank-transfer order left in refund_pending by recording the credit note refund', async () => {
    const f = await fixture()
    const b = await order(f, { prefix: 'paid-trial-change', revision: 2, digit: 'b', paid: true, journal: 'prewrite', provider: 'bank_transfer' })
    await target(f, b.target)
    await recoverPaidFulfillment(pool, recoveryTime)
    expect(await state(b.orderId)).toMatchObject({ payment_state: 'refund_pending', cancelled: true })
    const note = (await pool.query("SELECT ia.id FROM invoice_adjustments ia JOIN invoices i ON i.id=ia.invoice_id WHERE i.order_id=$1 AND ia.status='pending'", [b.orderId])).rows[0]
    await refundCreditNote(pool, { adjustment_id: note.id, actor: { issuer: 'vendor-test', actorUid: 7 }, request: { external_reference: 'BANK-OUT-1', reason: 'Returned by bank transfer' } })
    expect((await state(b.orderId)).payment_state).toBe('refunded')
    expect((await pool.query("SELECT status FROM commercial_outbox WHERE aggregate_id=$1 AND kind='reconcile.refund'", [b.orderId])).rows)
      .toEqual([{ status: 'done' }])
  })

  it('leaves a change that owes nothing and was refused before any write failed and visible, with nothing dropped or refunded', async () => {
    const f = await fixture()
    const a = await order(f, { prefix: 'trial-change', revision: 2, digit: 'b', journal: 'prewrite' })
    await target(f, a.target)
    await recoverPaidFulfillment(pool, recoveryTime)
    expect(await state(a.orderId)).toMatchObject({ payment_state: 'not_required', cancelled: false, fulfillment_state: 'needs_intervention' })
    expect((await pool.query('SELECT job_id FROM fulfillment_effects WHERE order_id=$1', [a.orderId])).rows[0].job_id).toBe(a.jobId)
    expect((await pool.query('SELECT target_revision_id FROM subscriptions WHERE id=$1', [f.subscription])).rows[0].target_revision_id).toBe(a.target)
    expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE aggregate_id=$1 AND kind='reconcile.refund'", [a.orderId])).rowCount).toBe(0)
  })
  it('F2 frees the renewal period of a paid order cancelled for undelivered fulfilment so it is invoiced again', async () => {
    const f = await fixture()
    const b = await order(f, { prefix: 'paid-trial-change', revision: 2, digit: 'b', paid: true, journal: 'prewrite', provider: 'bank_transfer' })
    await target(f, b.target)
    await pool.query("INSERT INTO renewals(id,subscription_id,period_start,period_end,order_id,status) VALUES($1,$2,'2026-11-19','2026-12-19',$3,'paid')", [randomUUID(), f.subscription, b.orderId])
    await recoverPaidFulfillment(pool, recoveryTime)
    expect(await state(b.orderId)).toMatchObject({ payment_state: 'refund_pending', cancelled: true })
    expect((await pool.query('SELECT status FROM renewals WHERE order_id=$1', [b.orderId])).rows).toEqual([{ status: 'superseded' }])
    // The period has no live renewal any more: a new one for it can be created.
    await expect(pool.query("INSERT INTO renewals(id,subscription_id,period_start,period_end) VALUES($1,$2,'2026-11-19','2026-12-19')", [randomUUID(), f.subscription])).resolves.toBeTruthy()
  })

  it('F3 does not retry a fenced uncertain job again on every tick after it fails once more', async () => {
    const f = await fixture()
    const b = await order(f, { prefix: 'paid-branches', revision: 2, digit: 'b', paid: true, journal: 'possible', branch: true })
    await target(f, b.target)
    await recoverPaidFulfillment(pool, recoveryTime)
    expect(await state(b.orderId)).toMatchObject({ fulfillment_state: 'queued', fulfillment_retry_at: new Date(recoveryTime.getTime() + 60 * 60_000) })
    // The host fails the same job again, with the retries already used up.
    await pool.query("UPDATE shared_jobs SET state='needs_intervention' WHERE id=$1", [b.jobId])
    await pool.query("UPDATE orders SET fulfillment_state='needs_intervention',fulfillment_retries=3 WHERE id=$1", [b.orderId])
    await transaction(pool, tx => scheduleFulfillmentRecovery(tx, { id: b.orderId, fulfillment_retries: 3 }, 'observed_mismatch'))
    await recoverPaidFulfillment(pool, new Date(recoveryTime.getTime() + 30 * 60_000))
    expect((await pool.query('SELECT state FROM shared_jobs WHERE id=$1', [b.jobId])).rows[0].state).toBe('needs_intervention')
    await recoverPaidFulfillment(pool, new Date(recoveryTime.getTime() + 61 * 60_000))
    expect((await pool.query('SELECT state FROM shared_jobs WHERE id=$1', [b.jobId])).rows[0].state).toBe('queued')
  })
})
