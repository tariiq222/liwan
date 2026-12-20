import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import { listAgreements } from '../commercial/agreements.js'
import { sendBillingNotices } from '../commercial/billing-notices.js'
import { applyDunning, generateRenewals } from '../commercial/renewals.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { expireTrials } from '../commercial/trial-expiry.js'
import { migrateThrough, monthly, seedRelease, url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
const START = '2026-12-01', END = '2027-01-01', TERM_END = '2027-12-01'

suite('schema 101: every subscription revision becomes an agreement', () => {
  const dbName = `liwan_control_scratch_agreements${randomUUID().replace(/-/g, '').slice(0, 8)}`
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
  beforeEach(async () => { await pool.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public'); await migrateThrough(pool, 100) })

  type Account = { customer: string; id: string }
  async function account(name: string): Promise<Account> {
    const customer = randomUUID(), id = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_login) VALUES($1,$2,$3)', [customer, name, `${customer}@example.test`])
    await pool.query("INSERT INTO subscriptions(id,customer_id,state) VALUES($1,$2,'pending')", [id, customer])
    return { customer, id }
  }
  async function charge(a: Account, minor: number, period = { start: START, end: END }) {
    const id = randomUUID()
    const lines = minor ? [{ key: 'base', kind: 'base', description: 'Plan', quantity: 1, amount_minor: minor, period_start: period.start, period_end: period.end, source_id: id }] : []
    await pool.query('INSERT INTO charges(id,customer_id,payload,digest) VALUES($1,$2,$3,$4)', [id, a.customer, JSON.stringify({ id, customer_id: a.customer, subscription_id: a.id, expected_subscription_revision: 1, currency: 'SAR', exponent: 2, lines,
      subtotal_minor: minor, tax_minor: 0, total_minor: minor, effective_date: period.start, period, recurring_total_minor: minor, digest: 'd'.repeat(64) }), 'd'.repeat(64)])
    return id
  }
  /** A revision as schema 100 leaves one: what it runs and costs stands in the snapshot. */
  async function revise(a: Account, number: number, recurring: number, over: Record<string, unknown> = {}) {
    const id = randomUUID(), plan = (await pool.query('SELECT id,plan_id,name FROM plan_revisions WHERE available LIMIT 1')).rows[0], charge_id = await charge(a, recurring)
    const snapshot = { plan_revision_id: plan.id, policy_revision_id: randomUUID(), bundle_revision_ids: [], terms_revision_id: null, apps: ['crm', 'projects'], users: 5, storage_mb: 30720, limits: {}, extra_branch_count: 3, included_extra_branches: 1,
      trial_days: 0, currency: 'SAR', exponent: 2, recurring_minor: recurring, extra_branches_minor: 0, sold_as: { id: plan.plan_id, name: plan.name }, cadence: monthly, period_start: START, period_end: END, term_start: START, term_end: TERM_END,
      pricing: { plan_revision_id: plan.id, bundle_revision_ids: [], base_minor: recurring, bundle_minor: {}, paid_extra_branches: 0, branch_unit_minor: 0 },
      entitlement: { catalog_release_id: await seedRelease(pool), modules: ['liwan_core'], features: { 'users.limit': 5 }, digest: 'b'.repeat(64), compiler_version: 1 }, ...over }
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id) VALUES($1,$2,$3,$4,$5)', [id, a.id, number, JSON.stringify(snapshot), charge_id])
    return { id, charge: charge_id, recurring }
  }
  async function order(a: Account, target: string, o: { charge: string; due: number; kind?: string; payment?: string; applied?: boolean; key?: string; cancelled?: boolean }) {
    const id = randomUUID()
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,payment_state,fulfillment_state,effective_at,idempotency_key,request_digest,due_now_minor,currency,exponent,cancelled)
      VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,'d',$11,'SAR',2,$12)`, [id, a.customer, a.id, o.kind ?? 'new', o.charge, target, o.payment ?? 'paid', o.applied ?? true ? 'applied' : 'not_started', `${START}T00:00:00+03:00`, o.key ?? id, o.due, o.cancelled ?? false])
    return id
  }
  async function bill(a: Account, orderId: string, minor: number, paid = true) {
    const id = randomUUID()
    await pool.query(`INSERT INTO invoices(id,number,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,issued_at,due_at)
      VALUES($1,$2,$3,$4,$5,'initial','issued','SAR',2,$6,0,$6,$7,$8,$9,$9)`, [id, `INV-${id}`, a.customer, a.id, orderId, minor, START, END, `${START}T09:00:00Z`])
    if (paid) await pool.query("UPDATE invoices SET status='paid',paid_at=$2 WHERE id=$1", [id, `${START}T10:00:00Z`])
    return id
  }
  const apply = (a: Account, revision: string, state = 'active') => pool.query('UPDATE subscriptions SET state=$3,applied_revision_id=$2,renewal_at=$4,revision=revision+1 WHERE id=$1', [a.id, revision, state, END])
  const target = (a: Account, revision: string) => pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [a.id, revision])
  async function running(name: string, minor: number, over: Record<string, unknown> = {}, state = 'active') {
    const a = await account(name), revision = await revise(a, 1, minor, over)
    await bill(a, await order(a, revision.id, { charge: revision.charge, due: minor }), minor)
    await apply(a, revision.id, state)
    return { ...a, revision }
  }
  const agreementOf = async (revision: string) => (await pool.query(`SELECT a.*,a.end_date::text AS ends,a.recurring_minor::int AS minor,ARRAY(SELECT app_id FROM agreement_applications p WHERE p.agreement_id=a.id ORDER BY 1) AS apps
    FROM agreements a JOIN subscription_revisions r ON r.agreement_id=a.id WHERE r.id=$1`, [revision])).rows[0]
  const money = async () => [
    (await pool.query('SELECT * FROM invoices ORDER BY id')).rows, (await pool.query('SELECT * FROM charges ORDER BY id')).rows, (await pool.query('SELECT * FROM orders ORDER BY id')).rows,
    (await pool.query('SELECT * FROM renewals ORDER BY id')).rows, (await pool.query('SELECT * FROM subscriptions ORDER BY id')).rows,
    (await pool.query("SELECT id,snapshot->'entitlement' AS entitlement,snapshot-'recurring_minor' AS rest FROM subscription_revisions ORDER BY id")).rows,
  ]

  it('keeps every invoice, charge, order, date and entitlement, and the next amount', async () => {
    const plain = await running('Plain', 10000)
    // Renewed once at a newer price than its revision holds: the last amount billed is what it pays.
    const repriced = await running('Repriced', 7000), dearer = await charge(repriced, 7500)
    const renewal = await order(repriced, repriced.revision.id, { charge: dearer, due: 7500, kind: 'renewal' })
    await pool.query("INSERT INTO renewals(id,subscription_id,period_start,period_end,status,order_id,invoice_id) VALUES($1,$2,$3,$4,'paid',$5,$6)", [randomUUID(), repriced.id, '2026-11-01', START, renewal, await bill(repriced, renewal, 7500)])
    const before = await money()
    await migrate(pool)
    expect(await money()).toEqual(before)

    expect(await agreementOf(plain.revision.id)).toMatchObject({ origin: 'conversion', status: 'active', version: 1, seller_account_id: null, apps: ['crm', 'projects'], users: 5, storage_mb: 30720, extra_branches: 3,
      cadence_unit: 'month', cadence_count: 1, term_months: null, ends: TERM_END, minor: 10000, setup_fee_minor: '0', starts: 'now' })
    expect((await agreementOf(repriced.revision.id)).minor).toBe(7500)
    for (const [a, due] of [[plain, 10000], [repriced, 7500]] as const)
      expect((await pool.query("SELECT s.renewal_at::text AS day,(r.snapshot->>'recurring_minor')::int AS next FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id WHERE s.id=$1", [a.id])).rows).toEqual([{ day: END, next: due }])
  })

  it('answers the guide of an agreement whose storage is not whole gigabytes, a started one counted whole', async () => {
    const a = await running('Odd storage', 10000, { apps: [], extra_branch_count: 0, included_extra_branches: 0, storage_mb: 15000 })
    await migrate(pool)
    for (const [item, minor, included] of [['user', 5000, 3], ['storage_gb', 1000, 10]]) await pool.query("INSERT INTO guide_prices(item,unit,guide_minor,floor_minor,currency,exponent,included) VALUES($1,'month',$2,$2,'SAR',2,$3)", [item, minor, included])
    expect((await listAgreements(pool, { customer_id: a.customer })).items).toEqual([expect.objectContaining({ guide_minor: 15000, floor_minor: 15000, needs_approval: false })])
  })

  it.each(['branch_add', 'branch_restore'])('bills what a paid %s after the last renewal made of the amount', async kind => {
    const a = await running('Branch bought', 10000), renewal = await order(a, a.revision.id, { charge: await charge(a, 10000), due: 10000, kind: 'renewal' })
    await pool.query("INSERT INTO renewals(id,subscription_id,period_start,period_end,status,order_id,invoice_id) VALUES($1,$2,$3,$4,'paid',$5,$6)", [randomUUID(), a.id, '2026-11-01', START, renewal, await bill(a, renewal, 10000)])
    const grown = await revise(a, 2, 13000)
    await order(a, grown.id, { charge: grown.charge, due: 1500, kind }); await apply(a, grown.id)
    await migrate(pool)
    expect((await agreementOf(grown.id)).minor).toBe(13000)
  })

  it('renews, duns, ends trials and writes to customers of every state at the amounts and dates they had', async () => {
    const now = new Date(`${END}T09:00:00+03:00`), run = { now, returnOrigin: fixedReturnOrigin('https://liwan.test') }
    const active = await running('Active', 10000), soon = await running('Soon', 8000), late = await running('Late', 9000, {}, 'past_due'), stopped = await running('Stopped', 6000, {}, 'suspended'), gone = await running('Gone', 5000, {}, 'cancelled')
    const trial = await account('Trial'), tried = await revise(trial, 1, 7000, { trial_days: 14 })
    await order(trial, tried.id, { charge: await charge(trial, 0), due: 0, payment: 'not_required' }); await apply(trial, tried.id, 'trialing')
    await pool.query('UPDATE subscriptions SET trial_ends_at=$2,revision=revision+1 WHERE id=$1', [trial.id, `${END}T00:00:00+03:00`])
    await pool.query("UPDATE subscriptions SET renewal_at='2027-01-04',revision=revision+1 WHERE id=$1", [soon.id])
    for (const a of [late, stopped]) await bill(a, await order(a, a.revision.id, { charge: await charge(a, a.revision.recurring), due: a.revision.recurring, kind: 'renewal', payment: 'awaiting_payment', applied: false }), a.revision.recurring, false)
    await pool.query("UPDATE subscriptions SET grace_ends_at=$2,revision=revision+1 WHERE id=$1", [late.id, `${START}T00:00:00+03:00`])
    await migrate(pool)
    await generateRenewals(pool, run)
    const billed = async (a: Account) => (await pool.query("SELECT i.total_minor::int AS minor,n.period_start::text AS start,n.period_end::text AS end FROM renewals n JOIN invoices i ON i.id=n.invoice_id WHERE n.subscription_id=$1", [a.id])).rows
    expect(await billed(active)).toEqual([{ minor: 10000, start: END, end: '2027-02-01' }])
    expect(await billed(trial)).toEqual([{ minor: 7000, start: END, end: '2027-02-01' }])
    for (const a of [soon, stopped, gone]) expect(await billed(a)).toEqual([])
    await expireTrials(pool, run); await applyDunning(pool, { now })
    const state = async (a: Account) => (await pool.query('SELECT state FROM subscriptions WHERE id=$1', [a.id])).rows[0].state
    expect(await Promise.all([active, soon, late, stopped, gone].map(state))).toEqual(['past_due', 'active', 'suspended', 'suspended', 'cancelled'])
    const sent: { to: string; text: string }[] = []
    await sendBillingNotices(pool, { ...run, mail: { send: async (m: any) => { sent.push(m); return { accepted: true, provider_message_id: 'p' } } } as never })
    expect(sent.find(m => m.to === `${soon.customer}@example.test`)?.text).toContain('2027-01-04')
  })

  it('gives each revision the state it is in, and a branch order the agreement it was placed under', async () => {
    const a = await running('Changed', 10000), second = await revise(a, 2, 20000)
    await order(a, second.id, { charge: second.charge, due: 20000, kind: 'change' }); await apply(a, second.id)
    const dropped = await revise(a, 3, 30000)
    await order(a, dropped.id, { charge: dropped.charge, due: 30000, kind: 'change', payment: 'awaiting_payment', applied: false, cancelled: true })
    const waiting = await revise(a, 4, 40000)
    await order(a, waiting.id, { charge: waiting.charge, due: 40000, kind: 'change', payment: 'awaiting_payment', applied: false }); await target(a, waiting.id)
    const branched = await running('Branched', 10000), place = await revise(branched, 2, 10000)
    await order(branched, place.id, { charge: await charge(branched, 0), due: 0, kind: 'branch_add', payment: 'not_required', applied: false }); await target(branched, place.id)
    const ended = await running('Ended', 10000, {}, 'cancelled')
    await migrate(pool)
    const states = await Promise.all([a.revision, second, dropped, waiting, ended.revision].map(async r => (await agreementOf(r.id)).status))
    expect(states).toEqual(['superseded', 'active', 'withdrawn', 'issued', 'ended'])
    expect((await agreementOf(place.id)).id).toBe((await agreementOf(branched.revision.id)).id)
    expect((await pool.query('SELECT count(*)::int AS n FROM agreements WHERE customer_id=$1', [branched.customer])).rows[0].n).toBe(1)
  })

  it('freezes an agreement once issued, and forbids a revision without one', async () => {
    const a = await running('Frozen', 10000)
    await migrate(pool)
    const { id } = await agreementOf(a.revision.id)
    await expect(pool.query('UPDATE agreements SET recurring_minor=1 WHERE id=$1', [id])).rejects.toThrow('agreement_immutable')
    await expect(pool.query("UPDATE agreements SET status='draft' WHERE id=$1", [id])).rejects.toThrow(/agreement_transition_invalid|check constraint/)
    await expect(pool.query('DELETE FROM agreements WHERE id=$1', [id])).rejects.toThrow('agreement_immutable')
    await expect(pool.query("INSERT INTO agreement_applications(agreement_id,app_id) VALUES($1,'finance')", [id])).rejects.toThrow('agreement_immutable')
    await expect(pool.query("INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id) VALUES($1,$2,9,'{}',$3)", [randomUUID(), a.id, a.revision.charge])).rejects.toMatchObject({ code: '23502', column: 'agreement_id' })
    expect((await pool.query('SELECT 1 FROM guide_prices')).rowCount).toBe(0)
  })

  it.each([
    ['applications', { apps: undefined }], ['users', { users: undefined }], ['a first user', { users: 0 }], ['storage', { storage_mb: undefined }], ['a price', { recurring_minor: undefined }],
    ['an end', { term_end: undefined }], ['a cadence', { cadence: { unit: 'week', count: 1 } }], ['a known release', { entitlement: { catalog_release_id: randomUUID(), features: {} } }],
  ])('stops and names the revision without %s, and changes nothing', async (_name, over) => {
    const good = await running('Good', 10000), bad = await running('Bad', 10000, over)
    const message = await migrate(pool).then(() => '', (error: Error) => error.message)
    expect(message).toContain(`${bad.revision.id} (subscription ${bad.id})`)
    expect(message).not.toContain(good.revision.id)
    expect((await pool.query('SELECT max(version) AS v FROM schema_migrations')).rows[0].v).toBe(100)
    expect((await pool.query("SELECT to_regclass('agreements') AS t")).rows[0].t).toBeNull()
  })
})
