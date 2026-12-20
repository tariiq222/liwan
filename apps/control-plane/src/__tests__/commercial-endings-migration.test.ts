import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { loadMigrations, migrate } from '../db.js'
import { processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { recoverInterrupted } from '../shared/subscription-reconcile.js'
import { generateRenewals } from '../commercial/renewals.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { expireTrials } from '../commercial/trial-expiry.js'
import { syncTenantStatus } from '../commercial/suspension.js'
import { url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip

suite('schema 098: one way to stop an account', () => {
  const dbName = `liwan_control_scratch_endings${randomUUID().replace(/-/g, '').slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let created = false

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName) })
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })
  beforeEach(async () => { await pool.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public') })

  /** A database that really stopped at `last`: every file up to it applied as it is, nothing put back by hand. */
  async function upTo(last: number) {
    await pool.query('CREATE TABLE IF NOT EXISTS schema_migrations(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())')
    const applied = new Set((await pool.query('SELECT version FROM schema_migrations')).rows.map(r => r.version))
    const client = await pool.connect()
    try {
      for (const [version, body] of await loadMigrations()) {
        if (version > last || applied.has(version)) continue
        await client.query('BEGIN')
        await client.query("SET LOCAL liwan.seal_payment_tokens = 'on'")
        await client.query(body)
        await client.query('INSERT INTO schema_migrations(version) VALUES($1)', [version])
        await client.query('COMMIT')
      }
    } finally { client.release() }
  }
  const stateAt097 = () => upTo(97)
  async function seed(set: string, pushed: { status: string; reason: string | null }) {
    const tenant = randomUUID(), customer = randomUUID(), id = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'T','saas','dedicated_managed',$2,true)", [tenant, slug])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.end.test`, `liwan_scratch_${slug.slice(1)}`])
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Co',$2)", [customer, tenant])
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,'active')", [id, customer, tenant])
    await pool.query(`UPDATE subscriptions SET ${set},revision=revision+1 WHERE id=$1`, [id])
    await pool.query('UPDATE subscriptions SET tenant_status_pushed=$2,tenant_suspension_reason_pushed=$3 WHERE id=$1', [id, pushed.status, pushed.reason])
    return { id, customer, tenant }
  }
  const row = async (id: string) => (await pool.query('SELECT * FROM subscriptions WHERE id=$1', [id])).rows[0]
  const active = { status: 'active', reason: null }

  it('migrates an empty database', async () => {
    await migrate(pool, { allowEmptyDatabase: true })
    expect((await pool.query("SELECT 1 FROM information_schema.columns WHERE table_name='subscriptions' AND column_name='suspended_from'")).rowCount).toBe(0)
    expect((await pool.query("SELECT 1 FROM pg_indexes WHERE indexname='subscriptions_tenant_status_pending' AND indexdef LIKE '%cancelled%'")).rowCount).toBe(1)
  })

  it('gives a vendor-suspended account its own state back, keeps it stopped, and leaves every other account as it was', async () => {
    await stateAt097()
    const vendor = { status: 'suspended', reason: 'vendor' }
    const plain = await seed("grace_ends_at=now()", active)
    const trial = await seed("state='trialing',trial_ends_at=now() + interval '5 days'", active)
    const unpaid = await seed("state='suspended'", { status: 'suspended', reason: 'non_payment' })
    const heldTrial = await seed("state='suspended',manual_suspension=true,suspended_from='trialing',trial_ends_at=now() + interval '5 days'", vendor)
    const heldLate = await seed("state='suspended',manual_suspension=true,suspended_from='past_due'", vendor)
    const before = new Map(await Promise.all([plain, trial, unpaid, heldTrial, heldLate].map(async s => [s.id, await row(s.id)] as const)))

    await migrate(pool)

    for (const [s, state, changes] of [[heldTrial, 'trialing', 2], [heldLate, 'past_due', 1]] as const) {
      const was = before.get(s.id)
      expect(await row(s.id)).toMatchObject({ state, manual_suspension: true, revision: was.revision + changes, left_service_at: was.left_service_at, tenant_status_pending_since: null })
    }
    for (const s of [plain, trial, unpaid]) {
      // The columns the migration drops. A running trial also renews on the day it ends.
      const { suspended_from: _from, trial_outcome: _outcome, trial_ended_at: _ended, trial_paid_through: _through, ...was } = before.get(s.id)
      expect(await row(s.id)).toEqual(s === trial ? { ...was, revision: was.revision + 1, renewal_at: expect.any(Date) } : was)
    }
    expect(await syncTenantStatus(pool, { runner: async () => ({}) })).toEqual({ pushed: [], failed: [] })
  })

  it('stops an account that was already cancelled, and one the refund or the cancellation was still dropping to the free base', async () => {
    await stateAt097()
    const cancelled = await seed("state='cancelled'", active)
    const dropping = await seed("cancel_requested_at=now(),cancel_requested_by='customer'", active)
    const trialEnd = await seed('grace_ends_at=NULL,trial_ended_at=now()', active)
    const settled = await seed('grace_ends_at=now()', active)
    const lock = async (s: { id: string }, cause: string, state: string) => {
      const revision = randomUUID()
      await pool.query("INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,'{}',$3)", [revision, s.id, randomUUID()])
      await pool.query(`INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,armed_at,trial_ended_at,cause,state) VALUES($1,$2,'2026-10-01',now(),now(),$3,$4)`, [s.id, revision, cause, state])
    }
    await lock(dropping, 'cancelled', 'pending'); await lock(trialEnd, 'trial_end', 'pending'); await lock(settled, 'refund', 'done')

    await migrate(pool)

    expect((await row(cancelled.id)).tenant_status_pending_since).toBeInstanceOf(Date)
    expect(await row(dropping.id)).toMatchObject({ state: 'cancelled', cancel_requested_at: null, cancel_requested_by: null, auto_renew_enabled: false })
    expect((await row(dropping.id)).left_service_at).toBeInstanceOf(Date)
    expect((await row(trialEnd.id)).state).toBe('trialing')
    expect((await row(settled.id)).state).toBe('active')
    const pushes: unknown[] = []
    await syncTenantStatus(pool, { runner: async input => { pushes.push(input) } })
    expect(pushes).toHaveLength(2)
    for (const s of [cancelled, dropping]) expect(pushes).toContainEqual({ tenant_id: s.tenant, status: 'suspended', suspension_reason: 'non_payment' })
  })
  /** An applied revision on the seeded 14-day plan, as a delivered order leaves it. */
  async function applied(s: { id: string }, revision = 1) {
    const id = randomUUID(), plan = (await pool.query("SELECT id FROM plan_revisions WHERE status='published' AND available AND trial_days=14 LIMIT 1")).rows[0].id
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,$3,$4,$5)', [id, s.id, revision, JSON.stringify({ plan_revision_id: plan, entitlement: { modules: ['liwan_core'], features: { 'users.limit': 3 }, digest: 'b'.repeat(64), compiler_version: 1 } }), randomUUID()])
    return id
  }
  async function deliver(s: { id: string }) {
    const id = await applied(s)
    await pool.query('UPDATE subscriptions SET applied_revision_id=$2,revision=revision+1 WHERE id=$1', [s.id, id])
    return id
  }
  /** An order targeting a new revision; `line` also issues its unpaid invoice with one line of that kind. */
  async function placed(s: { id: string; customer: string }, o: { payment: string; fulfillment: string; key: string; line?: string }) {
    const id = randomUUID(), target = await applied(s, 2), invoice = randomUUID()
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent)
      VALUES($1,$2,$3,'change',$4,$5,$6,$7,$8,'d',11500,'SAR',2)`, [id, s.customer, s.id, randomUUID(), target, o.payment, o.fulfillment, `${o.key}:${id}`])
    await pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [s.id, target])
    if (!o.line) return { id, target, invoice: null }
    await pool.query(`INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,due_at)
      VALUES($1,$2,$3,$4,'change','issued','SAR',2,11500,0,11500,'2026-12-01','2027-01-01',now())`, [invoice, s.customer, s.id, id])
    await pool.query(`INSERT INTO invoice_lines(id,invoice_id,position,key,kind,timing,description,quantity,unit_minor,amount_minor,currency,exponent,period_start,period_end,source_revision_id)
      VALUES($1,$2,0,'l',$3,'now','Line',1,11500,11500,'SAR',2,'2026-12-01','2027-01-01',$4)`, [randomUUID(), invoice, o.line, target])
    return { id, target, invoice }
  }
  const lockOn = async (s: { id: string }, cause: string, state: string, ended: string, order: string | null = null) => pool.query(
    `INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,armed_at,trial_ended_at,cause,state,order_id) SELECT id,applied_revision_id,$3::timestamptz::date,now(),$3,$2,$4,$5 FROM subscriptions WHERE id=$1`, [s.id, cause, ended, state, order])
  const day = (iso: string) => new Date(iso).toISOString()
  const orderOf = async (id: string) => (await pool.query(`SELECT o.cancelled,i.status,(SELECT r.status FROM renewals r WHERE r.order_id=o.id) AS renewal FROM orders o LEFT JOIN invoices i ON i.order_id=o.id WHERE o.id=$1`, [id])).rows[0]

  it('carries a running trial over: it renews on its last day, a waiting one starts now, and nothing it has not paid is owed', async () => {
    await stateAt097()
    const waiting = await seed("state='trialing'", active); await deliver(waiting)
    const trial = async () => { const s = await seed("state='trialing',trial_ends_at='2027-01-10T22:30:00Z'", active); await deliver(s); return s }
    const checkout = await trial(), topup = await trial(), claimed = await trial()
    const unpaid = { payment: 'awaiting_payment', fulfillment: 'not_started' }
    const first = await placed(checkout, { ...unpaid, key: 'trial-checkout', line: 'bundle' })
    await pool.query("INSERT INTO renewals(id,subscription_id,period_start,period_end,order_id,invoice_id) VALUES($1,$2,'2026-12-20','2027-01-20',$3,$4)", [randomUUID(), checkout.id, first.id, first.invoice])
    const credit = await placed(topup, { ...unpaid, key: 'k', line: 'ai_topup' }), paying = await placed(claimed, { ...unpaid, key: 'k', line: 'extra_user' })
    await pool.query("INSERT INTO bank_transfer_claims(invoice_id,value_date) VALUES($1,'2026-12-18')", [paying.invoice])
    const asked = Date.now()

    await migrate(pool)

    // 22:30 UTC is already the next day in Riyadh.
    expect((await pool.query('SELECT renewal_at::text AS day FROM subscriptions WHERE id=$1', [checkout.id])).rows[0].day).toBe('2027-01-11')
    expect(await row(checkout.id)).toMatchObject({ state: 'trialing', target_revision_id: null })
    expect(await orderOf(first.id)).toEqual({ cancelled: true, status: 'void', renewal: 'superseded' })
    for (const [s, o] of [[topup, credit], [claimed, paying]] as const) {
      expect(await orderOf(o.id)).toMatchObject({ cancelled: false, status: 'issued' })
      expect((await row(s.id)).target_revision_id).toBe(o.target)
    }
    const started = await row(waiting.id)
    expect(started.state).toBe('trialing')
    expect(Math.abs(started.trial_ends_at.getTime() - asked - 14 * 86_400_000)).toBeLessThan(60_000)
  })

  it('turns an undelivered drop back into a trial past its end, and a finished trial into a period it paid', async () => {
    await stateAt097()
    const ended = '2026-12-10T09:00:00Z'
    const of = async (set: string) => { const s = await seed(set, active); const revision = await deliver(s); return { ...s, revision } }
    const pending = await of("state='suspended'"), ordered = await of('grace_ends_at=now()'), settled = await of(`renewal_at='2027-01-10',trial_outcome='free_base',trial_ended_at='${ended}'`)
    const converted = await of(`renewal_at='2027-01-10',trial_outcome='converted',trial_ended_at='${ended}',trial_ends_at='2026-12-25T09:00:00Z'`)
    const never = await of("renewal_at='2027-01-10'")
    const drop = await placed(ordered, { payment: 'not_required', fulfillment: 'queued', key: 'free-base-lock' })
    await lockOn(pending, 'trial_end', 'pending', ended); await lockOn(ordered, 'first_invoice_unpaid', 'ordered', ended, drop.id); await lockOn(settled, 'trial_end', 'done', ended)
    await pool.query("INSERT INTO renewals(id,subscription_id,period_start,period_end,status) VALUES($1,$2,'2026-12-10','2027-01-10','paid')", [randomUUID(), converted.id])

    await migrate(pool)

    for (const s of [pending, ordered]) expect(await row(s.id)).toMatchObject({ state: 'trialing', trial_ends_at: new Date(ended), applied_revision_id: s.revision, target_revision_id: null })
    expect((await orderOf(drop.id)).cancelled).toBe(true)
    const periods = async (id: string) => (await pool.query('SELECT period_start::text AS a,period_end::text AS b,status FROM renewals WHERE subscription_id=$1', [id])).rows
    for (const s of [settled, converted]) {
      expect((await row(s.id)).trial_ends_at.toISOString()).toBe(day(ended))
      expect(await periods(s.id)).toEqual([{ a: '2026-12-10', b: '2027-01-10', status: 'paid' }])
    }
    expect(await row(never.id)).toMatchObject({ state: 'active', trial_ends_at: null })
    for (const s of [pending, ordered, never]) expect(await periods(s.id)).toEqual([])
    expect((await pool.query("SELECT to_regclass('free_base_locks') AS t")).rows[0].t).toBeNull()
  })

  it('closes a stuck or interrupted delivery of the old shape and delivers its order again under the same operation', async () => {
    await stateAt097()
    const made = []
    for (const [jobState, orderState] of [['needs_intervention', 'failed'], ['needs_intervention', 'needs_intervention'], ['running', 'applying']] as const) {
      const s = await seed("state='trialing',trial_ends_at='2027-01-10T09:00:00Z'", active); await deliver(s)
      const order = await placed(s, { payment: 'not_required', fulfillment: orderState, key: 'trial-change' }), operation = randomUUID(), id = randomUUID(), key = `${s.tenant}:${order.target}`
      await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,attempt_id,fence,lease_until,journal) VALUES($1,$2,$3,$4,$5,'i',1,'r',$6,$7,1,$8,$9)`,
        [id, s.tenant, key, JSON.stringify({ operation: 'reconfigure', authority: { order_id: order.id, target_revision_id: order.target, trial_ends_at: '2027-01-10T09:00:00.000Z' } }), 'a'.repeat(64), jobState, randomUUID(), jobState === 'running' ? new Date(0) : null, JSON.stringify({ stage: 'started' })])
      await pool.query('INSERT INTO fulfillment_effects(id,order_id,job_id,operation_id) VALUES($1,$2,$3,$4)', [randomUUID(), order.id, id, operation])
      await pool.query("UPDATE orders SET fulfillment_retries=3,fulfillment_failure_code='timeout' WHERE id=$1", [order.id])
      made.push({ s, order, operation, id, key })
    }

    await migrate(pool)

    // Nothing is left for the recovery to trip over.
    expect(await recoverInterrupted(pool)).toEqual([])
    for (const { s, order, operation, id, key } of made) {
      expect((await pool.query('SELECT state,lease_until,business_key=$2 AS keyed FROM shared_jobs WHERE id=$1', [id, key])).rows[0]).toEqual({ state: 'failed', lease_until: null, keyed: false })
      expect((await pool.query('SELECT job_id,operation_id FROM fulfillment_effects WHERE order_id=$1', [order.id])).rows).toEqual([{ job_id: null, operation_id: operation }])
      expect((await pool.query('SELECT fulfillment_state,fulfillment_retries,fulfillment_failure_code FROM orders WHERE id=$1', [order.id])).rows[0]).toEqual({ fulfillment_state: 'queued', fulfillment_retries: 0, fulfillment_failure_code: null })
      expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind='fulfillment.enqueue' AND aggregate_id=$1 AND status='pending'", [order.id])).rowCount).toBe(1)
      expect((await row(s.id)).target_revision_id).toBe(order.target)
    }
  })

  it('opens the period of a trial checkout paid but not delivered, and still delivers the configuration it bought', async () => {
    await stateAt097()
    const ended = '2026-12-20T09:00:00Z'
    const s = await seed(`renewal_at='2026-12-20',trial_outcome='converted',trial_ended_at='${ended}',trial_ends_at='2026-12-25T09:00:00Z'`, active); await deliver(s)
    const checkout = await placed(s, { payment: 'awaiting_payment', fulfillment: 'not_started', key: 'trial-checkout' })
    await pool.query("UPDATE orders SET kind='renewal',payment_state='paid',fulfillment_state='queued' WHERE id=$1", [checkout.id])
    await pool.query("INSERT INTO renewals(id,subscription_id,period_start,period_end,order_id,status) VALUES($1,$2,'2026-12-20','2027-01-20',$3,'paid')", [randomUUID(), s.id, checkout.id])
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload) VALUES($1,'fulfillment.enqueue',$2,'paid','{}')", [randomUUID(), checkout.id])

    await migrate(pool)
    const results = await processFulfillmentOutbox(pool, { limit: 10 })

    expect(results).toEqual([{ order_id: checkout.id, job_id: expect.any(String) }])
    expect((await pool.query('SELECT renewal_at::text AS day,state,target_revision_id FROM subscriptions WHERE id=$1', [s.id])).rows[0]).toEqual({ day: '2027-01-20', state: 'active', target_revision_id: checkout.target })
    expect((await pool.query('SELECT fulfillment_state,cancelled FROM orders WHERE id=$1', [checkout.id])).rows[0]).toEqual({ fulfillment_state: 'queued', cancelled: false })
  })

  it('a first period already paid ends the trial, also when the vendor had stopped the account, and is never asked for again', async () => {
    await stateAt097()
    const trial = "trial_ends_at='2026-12-25T09:00:00Z',renewal_at='2026-12-25'", stopped = `state='suspended',manual_suspension=true,suspended_from='trialing'`
    const make = async (set: string, delivered: boolean) => {
      const s = await seed(`${set}`, set.startsWith(stopped) ? { status: 'suspended', reason: 'vendor' } : active); await deliver(s)
      const checkout = await placed(s, { payment: 'awaiting_payment', fulfillment: 'not_started', key: 'trial-checkout' })
      await pool.query("UPDATE orders SET kind='renewal',payment_state='paid',fulfillment_state=$2 WHERE id=$1", [checkout.id, delivered ? 'applied' : 'queued'])
      await pool.query("INSERT INTO renewals(id,subscription_id,period_start,period_end,order_id,status) VALUES($1,$2,'2026-12-20','2027-01-20',$3,'paid')", [randomUUID(), s.id, checkout.id])
      if (delivered) await pool.query("UPDATE subscriptions SET applied_revision_id=$2,target_revision_id=NULL,trial_ends_at=NULL,renewal_at='2027-01-20',revision=revision+1 WHERE id=$1", [s.id, checkout.target])
      else await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload) VALUES($1,'fulfillment.enqueue',$2,'paid','{}')", [randomUUID(), checkout.id])
      return { ...s, checkout, held: set.startsWith(stopped), delivered }
    }
    const all = [await make(`state='trialing',${trial}`, false), await make(`${stopped},${trial}`, false), await make(`${stopped},${trial}`, true)]

    await migrate(pool)
    await processFulfillmentOutbox(pool, { limit: 10 })

    for (const s of all) {
      expect((await pool.query('SELECT renewal_at::text AS day,state,manual_suspension FROM subscriptions WHERE id=$1', [s.id])).rows[0]).toEqual({ day: '2027-01-20', state: 'active', manual_suspension: s.held })
      if (!s.delivered) expect((await pool.query('SELECT job_id IS NOT NULL AS sent FROM fulfillment_effects WHERE order_id=$1', [s.checkout.id])).rows).toEqual([{ sent: true }])
      expect((await pool.query("SELECT 1 FROM renewals WHERE subscription_id=$1", [s.id])).rowCount).toBe(1)
    }
    // Nothing reads them as trials: no first invoice on the old end, no end to run.
    expect(await generateRenewals(pool, { now: new Date('2026-12-26T09:00:00Z'), returnOrigin: fixedReturnOrigin('https://liwan.test') })).toEqual([])
    expect((await expireTrials(pool, { now: new Date('2026-12-26T09:00:00Z') })).ended).toEqual([])
  })

  it('delivers again what a queued job of the old shape carried, drops the mails of events that are gone and keeps what sign-up recorded', async () => {
    await stateAt097()
    const s = await seed("state='trialing',trial_ends_at='2027-01-10T09:00:00Z'", active), other = await seed('grace_ends_at=now()', active)
    await deliver(s); await deliver(other)
    const old = await placed(s, { payment: 'not_required', fulfillment: 'queued', key: 'trial-change' }), same = await placed(other, { payment: 'not_required', fulfillment: 'queued', key: 'k' })
    const job = async (o: { id: string }, tenant: string, authority: object) => {
      const id = randomUUID()
      await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason) VALUES($1,$2,$3,$4,$5,'i',1,'r')`,
        [id, tenant, id, JSON.stringify({ operation: 'reconfigure', authority: { order_id: o.id, ...authority } }), 'a'.repeat(64)])
      await pool.query('INSERT INTO fulfillment_effects(id,order_id,job_id,operation_id) VALUES($1,$2,$3,$4)', [randomUUID(), o.id, id, randomUUID()])
      return id
    }
    const stale = await job(old, s.tenant, { trial_ends_at: '2027-01-10T09:00:00.000Z', post_trial_features: {} }), current = await job(same, other.tenant, { trial_ends_at: null })
    const mail = (kind: string, key: string, payload: object) => pool.query('INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload) VALUES($1,$2,$3,$4,$5)', [randomUUID(), kind, s.id, key, JSON.stringify(payload)])
    await mail('free_base.locked', 'gone-1', {}); await mail('vendor.alert', 'gone-2', { event: 'trial_free_base' }); await mail('vendor.alert', 'kept', { event: 'payment_received' })
    await pool.query("INSERT INTO public_signup_trials(customer_id,email,mobile,terms_version,terms_accepted_at,terms_accepted_ip) VALUES($1,'a@end.test','+966555000111','v3','2026-12-01T09:00:00Z','192.0.2.7')", [s.customer])
    await pool.query("INSERT INTO public_signup_trials(customer_id,email,mobile) VALUES($1,'b@end.test','0555')", [other.customer])

    // 098 alone: the migration that adds the trial mark handles the jobs it leaves queued (see commercial-trial-lifecycle).
    await upTo(98)

    const states = new Map((await pool.query('SELECT id,state FROM shared_jobs')).rows.map(r => [r.id, r.state]))
    expect([states.get(stale), states.get(current)]).toEqual(['failed', 'queued'])
    expect((await pool.query('SELECT order_id,job_id FROM fulfillment_effects ORDER BY job_id')).rows).toEqual([{ order_id: same.id, job_id: current }, { order_id: old.id, job_id: null }])
    expect((await pool.query('SELECT kind,aggregate_id,dedupe_key FROM commercial_outbox ORDER BY dedupe_key')).rows).toEqual([
      { kind: 'vendor.alert', aggregate_id: s.id, dedupe_key: 'kept' }, { kind: 'fulfillment.enqueue', aggregate_id: old.id, dedupe_key: 'schema-098' }])
    const facts = async (id: string) => (await pool.query('SELECT terms_version,terms_accepted_at,host(terms_accepted_ip) AS ip,admin_mobile FROM customers WHERE id=$1', [id])).rows[0]
    expect(await facts(s.customer)).toEqual({ terms_version: 'v3', terms_accepted_at: new Date('2026-12-01T09:00:00Z'), ip: '192.0.2.7', admin_mobile: '+966555000111' })
    expect(await facts(other.customer)).toEqual({ terms_version: null, terms_accepted_at: null, ip: null, admin_mobile: null })
    expect((await pool.query("SELECT to_regclass('public_signup_trials') AS t")).rows[0].t).toBeNull()
  })
})
