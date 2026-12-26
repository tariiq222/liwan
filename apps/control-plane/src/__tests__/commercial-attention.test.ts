import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { attentionSchema } from '@liwan/commercial-contracts'
import { routesB } from '../commercial/routes-b.js'
import { migrate } from '../db.js'
import { url } from './commercial-helpers.js'
import { foundedWorkspace } from './helpers/founded-workspace.js'

const BILLING = ['vendor.read', 'vendor.billing.manage'] as any[]
const suite = url ? describe : describe.skip
suite('vendor attention list on PostgreSQL', () => {
  // A database of its own: the list is capped, and other suites leave hundreds of customers needing setup in the shared one.
  const dbName = `liwan_control_scratch_attention${randomUUID().slice(0, 8).replace(/-/g, '')}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let databaseCreated = false
  const tag = `at${randomUUID().slice(0, 8)}`
  const id = { overdue: randomUUID(), rejected: randomUUID(), blocked: randomUUID(), stalled: randomUUID(), setup: randomUUID(), renewing: randomUUID(), missed: randomUUID(), calm: randomUUID(), failedOp: randomUUID(), recovered: randomUUID(), inviteFailed: randomUUID(), inviteReissued: randomUUID(), issueFailed: randomUUID(), issueRecovered: randomUUID() }
  const tenants = { overdue: randomUUID(), failedOp: randomUUID(), recovered: randomUUID(), inviteFailed: randomUUID(), inviteReissued: randomUUID(), issueFailed: randomUUID(), issueRecovered: randomUUID() }
  const operationId = randomUUID()
  let rejectedFixture: { order: string; attempt: string; invoice: string }
  /** A paid invoice with its paying attempt, and a refund row the worker closed as failed. */
  async function refundFixture(customerId: string, s: { sub: string, rev: string }, row: { error?: string, refunded?: unknown, omitAttempt?: boolean } = {}) {
    const orderId = randomUUID(), attempt = randomUUID(), invoice = randomUUID()
    await pool.query("INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'new',$4,$5,'paid','applied',$6,'d',11500,'SAR',2)", [orderId, customerId, s.sub, randomUUID(), s.rev, randomUUID()])
    await pool.query("INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,due_at) VALUES($1,$2,$3,$4,'initial','paid','SAR',2,10000,1500,11500,'2026-01-01','2026-02-01',now())", [invoice, customerId, s.sub, orderId])
    await pool.query("INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,provider_ref,amount_minor,currency,exponent,status,kind) VALUES($1,$2,$3,'moyasar','live',$4,11500,'SAR',2,'succeeded','hosted_invoice')", [attempt, orderId, invoice, `moy-${attempt}`])
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status,processed_at) VALUES($1,'payment.intervention',$2,$3,$4,'failed',now() - interval '1 day')",
      [randomUUID(), orderId, attempt, JSON.stringify({ order_id: orderId, ...(row.omitAttempt ? {} : { attempt_id: attempt }), ...(row.refunded ? { refunded: row.refunded } : {}), error: row.error ?? 'refund_exceeds_payment' })])
    return { order: orderId, attempt, invoice }
  }

  const get = async (caps: any[], customerId?: string) => {
    const r = await routesB(pool, { method: 'GET', pathname: '/v1/commercial/attention', search: '', raw: '', issuer: 'attention-test', actor: 7, capabilities: caps }, new URL(`http://localhost/v1/commercial/attention${customerId ? `?customer_id=${customerId}` : ''}`))
    return attentionSchema.parse(r!.data)
  }
  const mine = <T extends { name: string }>(items: T[]) => items.filter(i => i.name.startsWith(tag))

  async function tenant(tenantId: string, name: string) {
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,$2,'saas','dedicated_managed',$3,false)", [tenantId, name, `target-${tenantId}`])
  }
  async function subscription(customerId: string, state: string, renewal: string | null, tenantId: string | null = null) {
    const sub = randomUUID(), rev = randomUUID()
    await pool.query('INSERT INTO subscriptions(id,customer_id,tenant_id,state,renewal_at) VALUES($1,$2,$3,$4,$5)', [sub, customerId, tenantId, state, renewal])
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [rev, sub, '{}', randomUUID()])
    return { sub, rev }
  }
  const order = (customerId: string, s: { sub: string, rev: string }, fulfillment: string, ageHours: number) => pool.query(
    "INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent,created_at) VALUES($1,$2,$3,'new',$4,$5,'paid',$6,$7,'d',0,'SAR',2,now() - make_interval(hours => $8::int))",
    [randomUUID(), customerId, s.sub, randomUUID(), s.rev, fulfillment, randomUUID(), ageHours])
  const invitation = (customerId: string, tenantId: string, status: string, ageHours: number, revoked = false, login = 'admin@example.test') => pool.query(
    "INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,revoked_at,delivery_status,created_at) VALUES($1,$2,$3,$4,$5,now() + interval '3 days',CASE WHEN $8::boolean THEN now() END,$6,now() - make_interval(hours => $7::int))",
    [randomUUID(), customerId, tenantId, login, randomUUID(), status, ageHours, revoked])
  const operation = (tenantId: string, status: string, id = randomUUID(), ageMinutes = 0) => pool.query(
    "INSERT INTO operations(id,tenant_id,actor_uid,issuer,type,status,request_id,reason,payload,payload_digest,created_at,updated_at) VALUES($1,$2,7,'attention-test','upgrade',$3,$4,'fixture','{}','d',now() - make_interval(mins => $5::int),now() - make_interval(mins => $5::int))",
    [id, tenantId, status, randomUUID(), ageMinutes])

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try {
      await admin.query(`CREATE DATABASE ${dbName}`)
      databaseCreated = true
    } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName) })
    await migrate(pool)
    await tenant(tenants.overdue, `${tag} overdue`); await tenant(tenants.failedOp, `${tag} failed op`); await tenant(tenants.recovered, `${tag} recovered`)
    for (const [key, name] of [['overdue', 'overdue'], ['rejected', 'rejected'], ['blocked', 'blocked'], ['stalled', 'stalled'], ['setup', 'setup'], ['renewing', 'renewing'], ['missed', 'missed'], ['calm', 'calm']] as const)
      await pool.query('INSERT INTO customers(id,name,tenant_id,commercial_setup_required) VALUES($1,$2,$3,$4)', [id[key], `${tag} ${name}`, key === 'overdue' ? tenants.overdue : null, key === 'setup'])
    const overdue = await subscription(id.overdue, 'past_due', null, tenants.overdue)
    await pool.query("INSERT INTO invoices(id,customer_id,subscription_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,issued_at,due_at) VALUES($1,$2,$3,'renewal','issued','SAR',2,100,15,115,'2026-01-01','2026-02-01',now() - interval '20 days',now() - interval '12 days')",
      [randomUUID(), id.overdue, overdue.sub])
    await pool.query("INSERT INTO invoices(id,customer_id,subscription_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,issued_at,due_at) VALUES($1,$2,$3,'renewal','issued','SAR',2,100,15,115,'2026-02-01','2026-03-01',now() - interval '5 days',now() - interval '2 days')",
      [randomUUID(), id.overdue, overdue.sub])
    const rejected = await subscription(id.rejected, 'active', new Date(Date.now() + 60 * 86_400_000).toISOString().slice(0, 10))
    await order(id.rejected, rejected, 'applied', 1)
    rejectedFixture = await refundFixture(id.rejected, rejected)
    const blocked = await subscription(id.blocked, 'past_due', new Date(Date.now() - 3 * 86_400_000).toISOString().slice(0, 10))
    await pool.query("UPDATE subscriptions SET billing_blocked_at=now() - interval '2 days' WHERE id=$1", [blocked.sub])
    await order(id.stalled, await subscription(id.stalled, 'pending', null), 'applying', 48)
    await subscription(id.renewing, 'active', new Date(Date.now() + 3 * 86_400_000).toISOString().slice(0, 10))
    await subscription(id.missed, 'active', new Date(Date.now() - 4 * 86_400_000).toISOString().slice(0, 10))
    const calm = await subscription(id.calm, 'active', new Date(Date.now() + 60 * 86_400_000).toISOString().slice(0, 10))
    await order(id.calm, calm, 'applying', 1)
    await operation(tenants.failedOp, 'failed', operationId)
    for (const key of ['inviteFailed', 'inviteReissued'] as const) {
      await tenant(tenants[key], `${tag} ${key}`)
      await pool.query('INSERT INTO customers(id,name,tenant_id) VALUES($1,$2,$3)', [id[key], `${tag} ${key}`, tenants[key]])
      await subscription(id[key], 'active', new Date(Date.now() + 60 * 86_400_000).toISOString().slice(0, 10), tenants[key])
    }
    // A re-issue revokes the older row. Failed for good after an earlier delivered one: listed. Failed, then re-issued and pending: cleared.
    await invitation(id.inviteFailed, tenants.inviteFailed, 'sent', 30, true); await invitation(id.inviteFailed, tenants.inviteFailed, 'failed', 1)
    await invitation(id.inviteReissued, tenants.inviteReissued, 'failed', 5, true); await invitation(id.inviteReissued, tenants.inviteReissued, 'queued', 1)
    // The first invitation could not be issued: the failed `invitation.issue` outbox row is all there is. A later re-issue clears it.
    for (const key of ['issueFailed', 'issueRecovered'] as const) {
      await tenant(tenants[key], `${tag} ${key}`)
      await pool.query('INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,$2,$3,$4)', [id[key], `${tag} ${key}`, tenants[key], 'admin@example.test'])
      const { sub } = await subscription(id[key], 'active', new Date(Date.now() + 60 * 86_400_000).toISOString().slice(0, 10), tenants[key])
      await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status,processed_at) VALUES($1,'invitation.issue',$2,'first-activation',$3,'failed',now())",
        [randomUUID(), sub, JSON.stringify({ subscription_id: sub, error: 'issue_failed' })])
    }
    await invitation(id.issueRecovered, tenants.issueRecovered, 'queued', 0)
    await operation(tenants.recovered, 'failed', randomUUID(), 10); await operation(tenants.recovered, 'succeeded', randomUUID(), 5)
  })
  afterAll(async () => {
    await pool?.end()
    if (!databaseCreated) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) }
    finally { await admin.end() }
  })

  it('lists each kind once per customer, most urgent first, naming the exact record', async () => {
    const { items } = await get(BILLING)
    expect(mine(items).map(i => [i.kind, i.name.slice(tag.length + 1)])).toEqual([
      ['past_due', 'overdue'], ['refund_rejected', 'rejected'], ['billing_blocked', 'blocked'], ['stalled_activation', 'stalled'], ['invitation_failed', 'inviteFailed'], ['invitation_failed', 'issueFailed'], ['operation_failed', 'failed op'], ['setup_required', 'setup'], ['renewal_missed', 'missed'], ['renewal_soon', 'renewing'],
    ])
    const byKind = Object.fromEntries(mine(items).map(i => [i.kind, i]))
    expect(byKind.past_due).toMatchObject({ customer_id: id.overdue, tenant_id: tenants.overdue, operation_id: null })
    expect(byKind.past_due!.invoice_id).not.toBeNull()
    expect(Date.now() - Date.parse(byKind.past_due!.since)).toBeGreaterThan(11 * 86_400_000)
    expect(Date.now() - Date.parse(byKind.past_due!.since)).toBeLessThan(13 * 86_400_000)
    expect(byKind.refund_rejected).toMatchObject({ customer_id: id.rejected, invoice_id: rejectedFixture.invoice, detail: 'refund_exceeds_payment' })
    expect(byKind.billing_blocked).toMatchObject({ customer_id: id.blocked, invoice_id: null, detail: null })
    expect(Date.now() - Date.parse(byKind.billing_blocked!.since)).toBeGreaterThan(1.9 * 86_400_000)
    expect(byKind.stalled_activation).toMatchObject({ customer_id: id.stalled, detail: 'applying' })
    const inviteFailed = mine(items).find(i => i.name.endsWith('inviteFailed'))!
    expect(inviteFailed).toMatchObject({ kind: 'invitation_failed', customer_id: id.inviteFailed, tenant_id: tenants.inviteFailed, operation_id: null, invoice_id: null, detail: null })
    expect(Date.now() - Date.parse(inviteFailed.since)).toBeLessThan(2 * 3_600_000)
    expect(mine(items).find(i => i.name.endsWith('issueFailed'))).toMatchObject({ kind: 'invitation_failed', customer_id: id.issueFailed, tenant_id: tenants.issueFailed, detail: null })
    expect(byKind.operation_failed).toMatchObject({ operation_id: operationId, tenant_id: tenants.failedOp, customer_id: null, detail: 'upgrade' })
    expect(byKind.setup_required).toMatchObject({ customer_id: id.setup })
  })

  it('lists a stuck or abandoned shared job once per workspace, until a later job verifies', async () => {
    const shared = async (key: string, jobs: [string, string, Record<string, unknown>?][]) => {
      const tenantId = randomUUID()
      await tenant(tenantId, `${tag} shared ${key}`)
      await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$2,$2,$2,false,1)', [tenantId, `s${randomUUID().slice(0, 8)}`])
      const ids: string[] = []
      for (const [index, [operation, state, authority]] of jobs.entries()) {
        const jobId = randomUUID(); ids.push(jobId)
        await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,created_at)
          VALUES($1::uuid,$2,$1::text,$3,$4,'attention-test',7,'fixture',$5,now() - make_interval(mins => $6::int))`,
        [jobId, tenantId, { operation, requestId: randomUUID(), ...(authority ? { authority } : {}) }, 'a'.repeat(64), state, 60 - index])
      }
      return { tenantId, ids }
    }
    const stuck = await shared('stuck', [['backup', 'needs_intervention']])
    const abandoned = await shared('abandoned', [['restore', 'failed']])
    const resolved = await shared('resolved', [['provision', 'needs_intervention'], ['provision', 'verified']])
    const aiPush = await shared('aipush', [['reconfigure', 'failed', { ai_push: 'true' }]])
    // An on-demand backup neither raises the item when it fails, nor hides or clears the one of a job that failed before it.
    const capture = await shared('capture', [['capture', 'failed']])
    const uncleared = await shared('uncleared', [['reconfigure', 'failed'], ['capture', 'failed'], ['capture', 'verified']])
    const { items } = await get(['vendor.read'])
    const listed = mine(items).filter(i => i.kind === 'shared_operation_failed')
    expect(listed.some(i => i.tenant_id === capture.tenantId)).toBe(false)
    expect(listed.find(i => i.tenant_id === uncleared.tenantId)).toMatchObject({ operation_id: uncleared.ids[0], detail: 'reconfigure' })
    expect(listed.map(i => i.name.slice(tag.length + 1)).sort()).toEqual(['shared abandoned', 'shared stuck', 'shared uncleared'])
    expect(listed.find(i => i.tenant_id === stuck.tenantId)).toMatchObject({ operation_id: stuck.ids[0], detail: 'backup', customer_id: null })
    expect(listed.find(i => i.tenant_id === abandoned.tenantId)).toMatchObject({ operation_id: abandoned.ids[0], detail: 'restore' })
    expect(listed.some(i => i.tenant_id === resolved.tenantId || i.tenant_id === aiPush.tenantId)).toBe(false)
  })

  it('hides overdue invoices from callers without billing access', async () => {
    const { items } = await get(['vendor.read'])
    expect(mine(items).map(i => i.kind)).not.toContain('past_due')
    expect(mine(items).map(i => i.kind)).toContain('billing_blocked')
    expect(mine(items).map(i => i.kind)).not.toContain('refund_rejected')
    expect(mine(items).every(i => i.invoice_id === null)).toBe(true)
    expect((await get(['vendor.read'])).counts.past_due).toBeNull()
  })

  it('limits the list to one customer, with the same billing rules, and refuses a malformed id', async () => {
    const own = await get(BILLING, id.overdue)
    expect(own.items.map(i => i.kind)).toContain('past_due')
    expect(own.items.every(i => i.customer_id === id.overdue)).toBe(true)
    expect(own.total).toBe(own.items.length)
    expect((await get(['vendor.read'], id.overdue)).items).toEqual([])
    expect((await get(BILLING, id.calm)).items).toEqual([])
    expect((await get(['vendor.read'], id.blocked)).items.map(i => i.kind)).toEqual(['billing_blocked'])
    await expect(get(BILLING, 'not-a-uuid')).rejects.toMatchObject({ status: 422 })
  })

  it('counts server-side and bounds the list, keeping the most urgent kinds', async () => {
    await pool.query("INSERT INTO customers(id,name,commercial_setup_required) SELECT gen_random_uuid(), $1 || ' bulk ' || n, true FROM generate_series(1,25) n", [tag])
    const r = await get(BILLING)
    expect(r.items).toHaveLength(20)
    // The first test's list, the shared jobs of the second (abandoned, stuck and uncleared; its failed on-demand backup adds none) and the bulk rows.
    const listedFirst = 10, sharedJobs = 3, bulk = 25
    expect(r.total).toBe(listedFirst + sharedJobs + bulk)
    expect(r.items.slice(0, 5).map(i => i.kind)).toEqual(['past_due', 'refund_rejected', 'billing_blocked', 'stalled_activation', 'invitation_failed'])
    expect(r.counts.past_due).toBe(1)
    expect(r.counts.stalled).toBeGreaterThanOrEqual(1)
    expect(r.counts.renewals).toBeGreaterThanOrEqual(1)
    expect(r.counts.setup_required).toBeGreaterThanOrEqual(1)
  })

  describe('a rejected refund and the credit that covers it', () => {
    const listed = async (customerId: string) => (await get(BILLING)).items.some(i => i.kind === 'refund_rejected' && i.customer_id === customerId)
    const credit = (fixture: { invoice: string }, customerId: string, reason: string, status: string, minor = 5000, cause = 'vendor_refund') => pool.query(
      `INSERT INTO invoice_adjustments(id,invoice_id,customer_id,kind,reason,amount_minor,currency,exponent,status,created_by,origin,cause)
       VALUES($1,$2,$3,'credit_note',$4,$5,'SAR',2,$6,'t',$7,$8) RETURNING id`,
      [randomUUID(), fixture.invoice, customerId, reason, minor, status, cause === 'vendor_refund' ? 'vendor' : 'system', cause])
    const rejectedCustomer = async () => {
      const customer = randomUUID()
      await pool.query('INSERT INTO customers(id,name) VALUES($1,$2)', [customer, `${tag} rejected-extra`])
      const s = await subscription(customer, 'active', new Date(Date.now() + 60 * 86_400_000).toISOString().slice(0, 10))
      return { customer, s }
    }

    it('says the money has not left for a failed worker refund, and that it left for a provider refund event', async () => {
      const { customer, s } = await rejectedCustomer()
      const f = await refundFixture(customer, s)
      await pool.query("UPDATE commercial_outbox SET kind='reconcile.refund' WHERE aggregate_id=$1", [f.order])
      const kindOf = async () => (await get(BILLING)).items.filter(i => i.customer_id === customer && i.kind.startsWith('refund_')).map(i => [i.kind, i.detail])
      expect(await kindOf()).toEqual([['refund_not_sent', 'refund_exceeds_payment']])
      await pool.query("UPDATE commercial_outbox SET kind='payment.intervention' WHERE aggregate_id=$1", [f.order])
      expect(await kindOf()).toEqual([['refund_rejected', 'refund_exceeds_payment']])
    })

    it('is shown without credit, cleared by any non-void credit of the invoice, and shown again when that credit is voided', async () => {
      expect(await listed(id.rejected)).toBe(true)
      // A duplicate-charge note is another payment's money and covers nothing.
      await credit(rejectedFixture, id.rejected, 'duplicate payment — manual review (attempt x)', 'pending', 11500, 'duplicate_payment')
      expect(await listed(id.rejected)).toBe(true)
      // An operator's wording never changes how a note counts: only the typed cause does.
      const vendor = (await credit(rejectedFixture, id.rejected, 'duplicate payment — manual review typed by the operator', 'pending', 11500)).rows[0].id
      expect(await listed(id.rejected)).toBe(false)
      await pool.query("UPDATE invoice_adjustments SET status='void' WHERE id=$1", [vendor])
      expect(await listed(id.rejected)).toBe(true)
    })
    it('never shows a rejected event whose refund the vendor credit already covered', async () => {
      const { customer, s } = await rejectedCustomer()
      const fixture = await refundFixture(customer, s, { error: 'refund_amount_missing' })
      await pool.query("DELETE FROM commercial_outbox WHERE aggregate_id=$1", [fixture.order])
      await credit(fixture, customer, 'Customer asked for the money back', 'applied', 11500)
      await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status,processed_at) VALUES($1,'payment.intervention',$2,'k',$3,'failed',now())",
        [randomUUID(), fixture.order, JSON.stringify({ order_id: fixture.order, attempt_id: fixture.attempt, error: 'refund_amount_missing' })])
      expect(await listed(customer)).toBe(false)
    })
    it('compares a known refunded figure with the credit and clears on a later processed event', async () => {
      const { customer, s } = await rejectedCustomer()
      const fixture = await refundFixture(customer, s, { error: 'refund_currency_mismatch', refunded: { currency: 'SAR', exponent: 2, minor: 8000 } })
      expect(await listed(customer)).toBe(true)
      await credit(fixture, customer, 'Part of it back', 'pending', 3000)
      expect(await listed(customer)).toBe(true) // 3000 does not cover 8000
      await credit(fixture, customer, 'The rest', 'pending', 5000)
      expect(await listed(customer)).toBe(false)
      const other = await rejectedCustomer()
      const second = await refundFixture(other.customer, other.s, { error: 'refund_amount_missing' })
      expect(await listed(other.customer)).toBe(true)
      await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status,processed_at) VALUES($1,'payment.intervention',$2,'later',$3,'done',now())",
        [randomUUID(), second.order, JSON.stringify({ order_id: second.order, attempt_id: second.attempt, refunded: { currency: 'SAR', exponent: 2, minor: 5000 } })])
      expect(await listed(other.customer)).toBe(false)
    })
    it('keeps a rejected row that names no attempt', async () => {
      const { customer, s } = await rejectedCustomer()
      const fixture = await refundFixture(customer, s, { error: 'attempt_id_missing', omitAttempt: true })
      await credit(fixture, customer, 'Customer asked for the money back', 'applied', 11500)
      expect(await listed(customer)).toBe(true)
    })
  })

  it('anchors renewals to the business day, whatever the session time zone', async () => {
    const day = (await pool.query("SELECT to_char((now() AT TIME ZONE 'Asia/Riyadh')::date + 3,'YYYY-MM-DD') AS d")).rows[0].d
    const customer = randomUUID()
    await pool.query("DELETE FROM customers WHERE name LIKE $1", [`${tag} bulk %`]) // the list is capped: make room below the setup rank
    await pool.query('INSERT INTO customers(id,name) VALUES($1,$2)', [customer, `${tag} zone`])
    await subscription(customer, 'active', day)
    for (const zone of ['UTC', 'Pacific/Kiritimati', 'America/Los_Angeles']) {
      const client = await pool.connect()
      try {
        await client.query(`SET TIME ZONE '${zone}'`)
        const r = await routesB(client as unknown as Pool, { method: 'GET', pathname: '/v1/commercial/attention', search: '', raw: '', issuer: 'attention-test', actor: 7, capabilities: BILLING }, new URL('http://localhost/v1/commercial/attention'))
        const found = attentionSchema.parse(r!.data).items.find(i => i.name === `${tag} zone`)
        // Midnight of that Riyadh day is 21:00 UTC of the day before.
        expect(Date.parse(found!.since)).toBe(Date.parse(`${day}T00:00:00+03:00`))
      } finally { client.release() }
    }
  })

  describe('a refund the provider returned but the worker has not recorded', () => {
    const unrecorded = async (customerId: string) => (await get(BILLING)).items.find(i => i.kind === 'refund_unrecorded' && i.customer_id === customerId)
    async function pending(providerRefund: string | null, ageHours: number, error = 'record_blocked') {
      const customer = randomUUID()
      await pool.query('INSERT INTO customers(id,name) VALUES($1,$2)', [customer, `${tag} unrecorded-${providerRefund}-${ageHours}`])
      const s = await subscription(customer, 'active', new Date(Date.now() + 60 * 86_400_000).toISOString().slice(0, 10))
      const fixture = await refundFixture(customer, s)
      await pool.query("DELETE FROM commercial_outbox WHERE kind='payment.intervention' AND aggregate_id=$1", [fixture.order])
      await pool.query(`INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status,created_at) VALUES($1,'reconcile.refund',$2,$3,$4,'pending',now() - make_interval(hours => $5))`,
        [randomUUID(), fixture.order, randomUUID(), JSON.stringify({ attempt_id: fixture.attempt, error, ...(providerRefund ? { provider_refund: providerRefund } : {}) }), ageHours])
      return { customer, invoice: fixture.invoice }
    }

    it('is listed after a day with its invoice and last error, and only for the vendor who may see billing', async () => {
      const returned = await pending('returned', 30), attempted = await pending('attempted', 25)
      expect(await unrecorded(returned.customer)).toMatchObject({ invoice_id: returned.invoice, detail: 'record_blocked' })
      expect(await unrecorded(attempted.customer)).toMatchObject({ invoice_id: attempted.invoice })
      expect((await get(['vendor.read'])).items.some(i => i.kind === 'refund_unrecorded')).toBe(false)
    })

    it('is not listed before a day, without a provider mark, or once the row is done', async () => {
      const young = await pending('returned', 23), unmarked = await pending(null, 48), done = await pending('returned', 48)
      expect(await unrecorded(young.customer)).toBeUndefined()
      expect(await unrecorded(unmarked.customer)).toBeUndefined()
      expect(await unrecorded(done.customer)).toBeDefined()
      await pool.query("UPDATE commercial_outbox SET status='done',processed_at=now() WHERE kind='reconcile.refund' AND payload->>'attempt_id' IN (SELECT id::text FROM payment_attempts WHERE invoice_id=$1)", [done.invoice])
      expect(await unrecorded(done.customer)).toBeUndefined()
    })
  })

  describe('card payment review and saved-card refusals', () => {
    const reviewKinds = (items: { kind: string, detail: string | null }[]) => items.filter(i => i.kind === 'form_payment_review' || i.detail?.startsWith('card_charge_refused')).map(i => i.detail)
    async function fixtures() {
      const customer = randomUUID(), orderId = randomUUID()
      await pool.query('INSERT INTO customers(id,name) VALUES($1,$2)', [customer, `${tag} card-review`])
      const s = await subscription(customer, 'active', new Date(Date.now() + 60 * 86_400_000).toISOString().slice(0, 10))
      await pool.query("INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent) VALUES($1,$2,$3,'renewal',$4,$5,'awaiting_payment','not_started',$6,'d',11500,'SAR',2)", [orderId, customer, s.sub, randomUUID(), s.rev, randomUUID()])
      const audit = (action: string, subject: string, metadata: object) => pool.query("INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,'system',$2,$3,'fixture',$4)", [randomUUID(), action, subject, JSON.stringify(metadata)])
      await audit('payment.form_attempt_needs_review', orderId, { attempt_id: randomUUID() })
      await audit('payment.saved_card_charge_refused', orderId, { code: 'invalid_request' })
      await audit('payment.form_payment_rejected', randomUUID(), { payment_id: `pay-${randomUUID()}`, reason: 'amount_mismatch' })
    }

    it('shows the review and the refusal only to a caller who may manage billing', async () => {
      await fixtures()
      expect(reviewKinds((await get(BILLING)).items)).toEqual(expect.arrayContaining(['attempt_needs_review', 'card_charge_refused: invalid_request', 'amount_mismatch']))
      expect(reviewKinds((await get(['vendor.read'])).items)).toEqual([])
    })
  })

  it('lists a founded customer whose first invitation could not be issued, until one is issued, and never as setup required', async () => {
    const before = (await get(BILLING)).counts.setup_required
    const failed = await foundedWorkspace(pool, `${tag} founded`, { delivered: true })
    const calm = await foundedWorkspace(pool, `${tag} founded calm`, { delivered: true })
    for (const dedupe of ['first-activation', 'again']) await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status,processed_at) VALUES($1,'invitation.issue',$2,$3,$4,'failed',now())",
      [randomUUID(), failed.tenant, dedupe, JSON.stringify({ tenant_id: failed.tenant, error: 'not_ready' })])
    expect((await get(BILLING, failed.customer)).items).toEqual([expect.objectContaining({ kind: 'invitation_failed', customer_id: failed.customer, tenant_id: failed.tenant, name: `${tag} founded`, detail: null })])
    expect((await get(BILLING, calm.customer)).items).toEqual([])
    expect((await get(BILLING)).counts.setup_required).toBe(before)
    await invitation(failed.customer, failed.tenant, 'queued', 0, false, failed.login)
    expect((await get(BILLING, failed.customer)).items).toEqual([])
  })

  describe('a quarantined onboarding', () => {
    /** A workspace customer whose onboarding and shared job are in these states; the quarantine never rewrites the verified job. */
    async function workspace(stage: string, jobState: string, error: string | null = null) {
      const customer = randomUUID(), tenantId = randomUUID(), hex = tenantId.replaceAll('-', ''), slug = `t${hex.slice(0, 20)}`
      const name = `${tag} onboarding ${hex.slice(0, 6)}`
      await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,$2,'saas','shared_managed',$3,true,'provisioning')", [tenantId, name, `inv-${tenantId}`])
      await pool.query('INSERT INTO customers(id,name,tenant_id) VALUES($1,$2,$3)', [customer, name, tenantId])
      await subscription(customer, 'active', new Date(Date.now() + 60 * 86_400_000).toISOString().slice(0, 10), tenantId)
      await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,false,1)', [tenantId, slug, `${slug}.h.test`, `liwan_scratch_${hex}`])
      const jobId = randomUUID(), digest = 'a'.repeat(64)
      await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state) VALUES($1,$2,'provision',$3,$4,'attention-test',7,'fixture',$5)", [jobId, tenantId, { operation: 'provision', requestId: randomUUID() }, digest, jobState])
      await pool.query(`INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,job_id,job_digest,stage,error_code)
        VALUES($1,$1,'attention-test',7,$2,'A','a@b.test',$3,$4,$5,$6,$7,$8,$9)`, [tenantId, digest, `${slug}.h.test`, slug, `liwan_scratch_${hex}`, jobId, digest, stage, error])
      return { customer, tenantId, name }
    }

    it('is listed by workspace name with the stored reason until the onboarding is repaired', async () => {
      const parked = await workspace('needs_intervention', 'verified', 'readiness_recheck_failed')
      const healthy = await workspace('active', 'verified')
      const own = await get(BILLING, parked.customer)
      expect(own.items).toEqual([expect.objectContaining({ kind: 'onboarding_needs_intervention', customer_id: parked.customer,
        tenant_id: parked.tenantId, operation_id: null, invoice_id: null, name: parked.name, detail: 'readiness_recheck_failed' })])
      expect(Date.now() - Date.parse(own.items[0]!.since)).toBeLessThan(60_000)
      expect((await get(BILLING, healthy.customer)).items).toEqual([])
      // A quarantined job is the `shared_operation_failed` item; the same fact is never listed twice.
      const both = await workspace('needs_intervention', 'needs_intervention', 'readiness_recheck_failed')
      expect((await get(BILLING, both.customer)).items.map(i => i.kind)).toEqual(['shared_operation_failed'])
      await pool.query("UPDATE shared_onboardings SET stage='verifying',error_code=NULL WHERE control_tenant_id=$1", [parked.tenantId])
      expect((await get(BILLING, parked.customer)).items).toEqual([])
    })
  })
})
