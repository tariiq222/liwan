import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { chargeLineKindSchema } from '@liwan/commercial-contracts'
import { migrate } from '../db.js'
import { listAudit } from '../audit-feed.js'
import { listAgreements } from '../commercial/agreements.js'
import { applyReceipt } from '../commercial/fulfillment.js'
import { sendBillingNotices } from '../commercial/billing-notices.js'
import { listInvoices } from '../commercial/invoices.js'
import { processLog, recordStep } from '../commercial/process-log.js'
import { applyDunning, generateRenewals } from '../commercial/renewals.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { expireTrials } from '../commercial/trial-expiry.js'
import { migrateThrough, monthly, seedRelease, url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
const START = '2026-12-01', END = '2027-01-01', TERM_END = '2027-12-01'
/** The policy with VAT that schema 12 seeds and no plan uses. */
const VAT_POLICY = '6f1c3d8e-0000-4000-8000-000000000001'
/** What a revision said of the plan it was sold from, and says no more. */
const SOLD_FROM = ['plan_revision_id', 'policy_revision_id', 'bundle_revision_ids', 'terms_revision_id', 'pricing', 'sold_as']
const DROPPED = ['commercial_plans', 'plan_revisions', 'commercial_bundles', 'bundle_revisions', 'revision_references', 'pricing_policy_revisions', 'customer_terms_revisions', 'commercial_quotes']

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
    (await pool.query("SELECT to_jsonb(r)-'set_aside_by' AS renewal FROM renewals r ORDER BY id")).rows, (await pool.query("SELECT to_jsonb(s)-'usage_awaited_since'-'restarted_at' AS subscription FROM subscriptions s ORDER BY id")).rows,
    (await pool.query("SELECT id,snapshot->'entitlement' AS entitlement,snapshot-'recurring_minor'-$1::text[] AS rest FROM subscription_revisions ORDER BY id", [SOLD_FROM])).rows,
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

  /** Terms of one customer with the audit row the old server wrote beside them. */
  async function oldTerms(a: Account, agreed: Record<string, unknown>, { at = `${START}T00:00:00Z`, audited = true } = {}) {
    const id = randomUUID()
    await pool.query("INSERT INTO customer_terms_revisions(id,customer_id,payload,reason,created_by,created_at) VALUES($1,$2,$3,'Agreed by phone','account:1',$4)", [id, a.customer, JSON.stringify({ id, customer_id: a.customer, reason: 'Agreed by phone', ...agreed }), at])
    if (audited) await pool.query("INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,'account:1','customer_terms.created',$2,'Agreed by phone',$3)", [randomUUID(), a.customer, JSON.stringify({ terms_revision_id: id })])
    return id
  }
  /** A published add-on, for everyone or for one customer. */
  async function oldBundle(audience: string | null = null) {
    const family = randomUUID(), id = randomUUID()
    await pool.query('INSERT INTO commercial_bundles(id) VALUES($1)', [family])
    await pool.query(`INSERT INTO bundle_revisions(id,bundle_id,version,name,description,audience,audience_customer_id,catalog_release_id,selections,domain_limits,prices,status,available,content_digest,validated_digest,published_at)
      VALUES($1,$2,1,'Apps','Apps','{}',$3,$4,'[]','{}','[]','published',true,'x','x',now())`, [id, family, audience, await seedRelease(pool)])
    return id
  }
  /** The plan on sale, copied for one customer. */
  async function oldPlan(audience: string) {
    const id = randomUUID()
    await pool.query(`INSERT INTO plan_revisions SELECT (jsonb_populate_record(p,jsonb_build_object('id',$1::uuid,'version',(SELECT max(version)+1 FROM plan_revisions WHERE plan_id=p.plan_id),'audience_customer_id',$2::text))).* FROM plan_revisions p WHERE p.available AND p.audience_customer_id IS NULL`, [id, audience])
    return id
  }
  async function oldQuote(a: Account, id: string, minor: number, digest = 'd'.repeat(64), recurring = minor) {
    const money = (value: number) => ({ currency: 'SAR', exponent: 2, minor: value })
    await pool.query("INSERT INTO commercial_quotes(id,customer_id,payload,digest,expires_at) VALUES($1,$2,$3,$4,now())", [id, a.customer, JSON.stringify({ id, due_now: money(minor), next_renewal: money(recurring) }), digest])
  }

  it('drops every plan, add-on, term, quote and policy, and every invoice, its lines, the process log and the audit feed read as before', async () => {
    const accounts: Account[] = []
    for (const state of ['active', 'trialing', 'past_due', 'suspended', 'cancelled']) {
      const a = await account(state), bundle = await oldBundle(a.customer), terms = await oldTerms(a, { limits: { 'projects.max_projects': 25 } }), plan = await oldPlan(a.customer)
      const revision = await revise(a, 1, 10000, { plan_revision_id: plan, bundle_revision_ids: [bundle], terms_revision_id: terms, limits: { 'projects.max_projects': 25 },
        pricing: { plan_revision_id: plan, bundle_revision_ids: [bundle], base_minor: 4000, bundle_minor: { [bundle]: 1000 }, paid_extra_branches: 2, branch_unit_minor: 1000, paid_users: 2, user_unit_minor: 500, paid_storage_gb: 20, storage_unit_minor: 100 } })
      const placed = await order(a, revision.id, { charge: revision.charge, due: 10000 }), invoice = await bill(a, placed, 10000)
      const kinds = chargeLineKindSchema.options.filter(kind => kind !== 'tax')
      for (const [position, kind] of kinds.entries()) await pool.query(`INSERT INTO invoice_lines(id,invoice_id,position,key,kind,timing,description,quantity,unit_minor,amount_minor,currency,exponent,period_start,period_end,source_revision_id)
        VALUES($1,$2,$3,$4,$4,'now',$5,1,$6,$6,'SAR',2,$7,$8,$9)`, [randomUUID(), invoice, position, kind, `Sold as ${kind}`, position ? 100 : 10000 - 100 * (kinds.length - 1), START, END, kind === 'bundle' ? bundle : plan])
      await apply(a, revision.id, state)
      await oldQuote(a, revision.charge, 10000); await oldQuote(a, randomUUID(), 99)
      await pool.query("INSERT INTO revision_references(revision_id,revision_kind,referenced_by_kind,referenced_by_id) VALUES($1,'bundle','plan',$2)", [bundle, plan])
      for (const [action, subject] of [['plan.publish', plan], ['bundle.publish', bundle]]) await pool.query("INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,'account:1',$2,$3,'Old sale','{}')", [randomUUID(), action, subject])
      await recordStep(pool, { step: 'subscription.suspended', actor: 'account:1', customer_id: a.customer, subject: a.id, reason: 'vendor_decision', changes: { subscription_state: { from: 'active', to: state } }, invoice_id: invoice })
      accounts.push(a)
    }
    const waiting = await account('pending'), wanted = await revise(waiting, 1, 8000)
    await bill(waiting, await order(waiting, wanted.id, { charge: wanted.charge, due: 8000, payment: 'awaiting_payment', applied: false }), 8000, false); await target(waiting, wanted.id)
    accounts.push(waiting)
    const read = async () => ({ rows: await money(), lines: (await pool.query('SELECT * FROM invoice_lines ORDER BY id')).rows, audit: (await pool.query('SELECT * FROM audit_events ORDER BY id')).rows, feed: await listAudit(pool, {}),
      customers: await Promise.all(accounts.map(async a => [await listInvoices(pool, { customer_id: a.customer }), await processLog(pool, a.customer, 1)])) })
    const before = await read()
    expect(before.feed.items.map(item => item.action)).toEqual(expect.arrayContaining(['plan.publish', 'bundle.publish', 'customer_terms.created', 'subscription.suspended']))
    await migrate(pool)
    expect(await read()).toEqual(before)
    expect((await pool.query('SELECT t FROM unnest($1::text[]) t WHERE to_regclass(t) IS NOT NULL', [DROPPED])).rows).toEqual([])
    expect((await pool.query('SELECT 1 FROM subscription_revisions WHERE snapshot ?| $1::text[]', [SOLD_FROM])).rowCount).toBe(0)
    expect((await pool.query("SELECT proname FROM pg_proc WHERE pronamespace='public'::regnamespace AND prosrc ~ 'plan_revision|bundle|quote|pricing_policy|customer_terms'")).rows).toEqual([])
  })

  const price = (minor: number) => ({ cadence: monthly, amount: { currency: 'SAR', exponent: 2, minor } })
  it.each<[string, (a: Account & { revision: { id: string; charge: string } }) => Promise<string>]>([
    ['a price whose parts do not add up', async a => (await revise(a, 2, 10000, { pricing: { base_minor: 9000, bundle_minor: { x: 500 } } })).id],
    ['a quote with another digest than its charge', async a => { await oldQuote(a, a.revision.charge, 10000, 'e'.repeat(64)); return a.revision.charge }],
    ['a quote due another amount than its charge', async a => { await oldQuote(a, a.revision.charge, 9000, undefined, 10000); return a.revision.charge }],
    ['a quote that renews at another amount than its charge', async a => { await oldQuote(a, a.revision.charge, 10000, undefined, 9000); return a.revision.charge }],
    ['terms the audit log does not hold', a => oldTerms(a, {}, { audited: false })],
    ['limits no subscription has', a => oldTerms(a, { limits: { 'projects.max_projects': 25 } })],
    ['a base price nobody was sold', a => oldTerms(a, { base_price: price(9000) })],
    ['add-on prices nobody was sold', a => oldTerms(a, { bundle_prices: { [randomUUID()]: price(900) }, limits: {} })],
    ['a branch price nobody was sold', a => oldTerms(a, { extra_branch_price: price(500) })],
    ['terms a later sale replaced and that were agreed again', async a => {
      const again = { base_price: price(9000) }, first = await oldTerms(a, again), second = await oldTerms(a, { base_price: price(8000) }, { at: `${START}T01:00:00Z` })
      await apply(a, (await revise(a, 2, 9000, { terms_revision_id: first })).id); await apply(a, (await revise(a, 3, 8000, { terms_revision_id: second })).id)
      return oldTerms(a, again, { at: `${START}T02:00:00Z` })
    }],
    ['a subscription sold with VAT', async a => { const taxed = await revise(a, 2, 10000, { policy_revision_id: VAT_POLICY }); await apply(a, taxed.id); return taxed.id }],
    ['a plan on sale to one customer who never bought it', a => oldPlan(a.customer)],
    ['an add-on on sale to one customer who never bought it', a => oldBundle(a.customer)],
  ])('stops and names %s, and changes nothing', async (_name, hold) => {
    const id = await hold(await running('Held', 10000))
    const message = await migrate(pool).then(() => '', (error: Error) => error.message)
    expect(message).toMatch(new RegExp(`These hold what no agreement, charge or audit row does.*${id}`))
    expect((await pool.query('SELECT max(version) AS v FROM schema_migrations')).rows[0].v).toBe(100)
    expect((await pool.query("SELECT to_regclass('agreements') AS t,to_regclass('plan_revisions')::text AS p")).rows).toEqual([{ t: null, p: 'plan_revisions' }])
  })

  it('goes on once the limits nobody was sold are taken back', async () => {
    const a = await running('Taken back', 10000)
    await oldTerms(a, { limits: { 'projects.max_projects': 25 } }); await oldTerms(a, {}, { at: `${START}T01:00:00Z` })
    await migrate(pool)
    expect((await agreementOf(a.revision.id)).status).toBe('active')
  })

  it('goes on with terms that say what the subscription was sold with under another id, and with VAT only on what is over', async () => {
    const a = await account('Same terms'), agreed = { base_price: price(9000), limits: { 'projects.max_projects': 25 } }
    const revision = await revise(a, 1, 9000, { terms_revision_id: await oldTerms(a, agreed) })
    await bill(a, await order(a, revision.id, { charge: revision.charge, due: 9000 }), 9000); await apply(a, revision.id)
    await oldTerms(a, agreed, { at: `${START}T01:00:00Z` })
    const old = await running('Was taxed', 10000, { policy_revision_id: VAT_POLICY })
    await apply(old, (await revise(old, 2, 10000)).id)
    await running('Over', 10000, { policy_revision_id: VAT_POLICY }, 'cancelled')
    await migrate(pool)
    expect((await agreementOf(revision.id)).minor).toBe(9000)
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

  it.each(['branch_add', 'branch_restore'])('gives a paid %s that raised the amount and is still to be delivered an agreement of its own', async kind => {
    const a = await running('Raised', 10000), renewal = await order(a, a.revision.id, { charge: await charge(a, 10000), due: 10000, kind: 'renewal' })
    await pool.query("INSERT INTO renewals(id,subscription_id,period_start,period_end,status,order_id,invoice_id) VALUES($1,$2,$3,$4,'paid',$5,$6)", [randomUUID(), a.id, '2026-11-01', START, renewal, await bill(a, renewal, 10000)])
    const grown = await revise(a, 2, 13000, { extra_branch_count: 4 })
    const placed = await order(a, grown.id, { charge: grown.charge, due: 1500, kind, applied: false }); await target(a, grown.id)
    await migrate(pool)
    expect(await agreementOf(a.revision.id)).toMatchObject({ status: 'active', minor: 10000, extra_branches: 3 })
    expect(await agreementOf(grown.id)).toMatchObject({ status: 'issued', minor: 13000, extra_branches: 4 })
    expect((await pool.query("SELECT (snapshot->>'recurring_minor')::int AS next FROM subscription_revisions WHERE id=$1", [grown.id])).rows).toEqual([{ next: 13000 }])
    // Its delivery applies it, which ends the one before.
    const tenant = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Customer','saas','dedicated_managed',$2,true)", [tenant, `c-${tenant}`])
    await pool.query('UPDATE customers SET tenant_id=$2 WHERE id=$1', [a.customer, tenant])
    await pool.query('UPDATE subscriptions SET tenant_id=$2,revision=revision+1 WHERE id=$1', [a.id, tenant])
    await pool.query("UPDATE orders SET fulfillment_state='queued' WHERE id=$1", [placed])
    await pool.query('INSERT INTO fulfillment_effects(id,order_id,operation_id) VALUES($1,$2,$2::uuid::text)', [randomUUID(), placed])
    await applyReceipt(pool, { order_id: placed, receipt: { order_id: placed, target_revision_id: grown.id, observed_entitlement_digest: 'b'.repeat(64), branch_bindings: [] } as never })
    expect([(await agreementOf(a.revision.id)).status, (await agreementOf(grown.id)).status]).toEqual(['superseded', 'active'])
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

  it('lets a draft be sent back or given up, and only a draft', async () => {
    const a = await running('Draft', 10000)
    await migrate(pool)
    const { id: issued, catalog_release_id } = await agreementOf(a.revision.id), draft = randomUUID(), other = await account('Other')
    const seller = (await pool.query("INSERT INTO vendor_accounts(email,display_name) VALUES('owner@example.test','Owner') RETURNING id")).rows[0].id
    await pool.query(`INSERT INTO agreements(id,customer_id,version,origin,status,digest,seller_account_id,catalog_release_id,users,storage_mb,extra_branches,trial_days,cadence_unit,cadence_count,end_date,recurring_minor,setup_fee_minor,currency,exponent,starts)
      VALUES($1,$2,1,'deal','draft',$3,$4,$5,5,10240,0,0,'month',1,$6,10000,0,'SAR',2,'now')`, [draft, other.customer, 'a'.repeat(64), seller, catalog_release_id, TERM_END])
    const back = "returned_by_account_id=$2,returned_at=now(),return_reason='Too low'"
    await expect(pool.query(`UPDATE agreements SET ${back} WHERE id=$1`, [issued, seller])).rejects.toThrow('agreement_immutable')
    await expect(pool.query("UPDATE agreements SET return_reason='Too low' WHERE id=$1", [draft])).rejects.toMatchObject({ code: '23514' })
    await pool.query(`UPDATE agreements SET ${back} WHERE id=$1`, [draft, seller])
    await expect(pool.query("UPDATE agreements SET status='withdrawn' WHERE id=$1", [draft])).rejects.toMatchObject({ code: '23514' })
    await pool.query("UPDATE agreements SET status='withdrawn',returned_by_account_id=NULL,returned_at=NULL,return_reason=NULL WHERE id=$1", [draft])
    await expect(pool.query("UPDATE agreements SET status='issued',issued_at=now(),issue_key=$2 WHERE id=$1", [draft, randomUUID()])).rejects.toThrow('agreement_immutable')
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
