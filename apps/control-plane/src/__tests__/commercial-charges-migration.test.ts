import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { appliedConfigurationSchema, chargeSchema } from '@liwan/commercial-contracts'
import { getAnalytics } from '../commercial/analytics.js'
import { attention } from '../commercial/attention.js'
import { sendBillingNotices } from '../commercial/billing-notices.js'
import { listClients } from '../commercial/clients.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { migrate } from '../db.js'
import { migrateThrough, money, seedPaymentMethod, url } from './commercial-helpers.js'
import { seedQuotedSale } from './helpers/quoted-sale.js'

const suite = url ? describe : describe.skip
const START = '2026-12-01', END = '2027-01-01'

suite('schema 100: what is billed and applied stands on its own', () => {
  const dbName = `liwan_control_scratch_charges${randomUUID().replace(/-/g, '').slice(0, 8)}`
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
  beforeEach(async () => { await pool.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public'); await migrateThrough(pool, 99) })

  type Account = { customer: string; id: string }
  type Sale = Partial<Pick<Parameters<typeof seedQuotedSale>[1], 'quoted' | 'sold'>> & { total: number }
  async function account(name: string): Promise<Account> {
    const customer = randomUUID(), id = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_login) VALUES($1,$2,$3)', [customer, name, `${customer}@example.test`])
    await pool.query("INSERT INTO subscriptions(id,customer_id,state) VALUES($1,$2,'pending')", [id, customer])
    return { customer, id }
  }
  async function revise(a: Account, number: number, sale: Sale) {
    const { quote, snapshot } = await seedQuotedSale(pool, { customer: a.customer, subscription: a.id, ...sale }), id = randomUUID()
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,$3,$4,$5)', [id, a.id, number, JSON.stringify(snapshot), quote])
    return { id, quote, snapshot }
  }
  async function order(a: Account, o: { quote: string; target: string; due: number; kind?: string; payment?: string; expected?: string; replaces?: string }) {
    const id = randomUUID()
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,expected_applied_revision_id,replaces_order_id,payment_state,fulfillment_state,effective_at,idempotency_key,request_digest,due_now_minor,currency,exponent)
      VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,'d',$13,'SAR',2)`, [id, a.customer, a.id, o.kind ?? 'new', o.quote, o.target, o.expected ?? null, o.replaces ?? null, o.payment ?? 'paid', o.payment ? 'not_started' : 'applied', `${START}T00:00:00+03:00`, id, o.due])
    return id
  }
  async function bill(a: Account, orderId: string, lines: { key: string; kind: string; minor: number }[], status = 'paid') {
    const id = randomUUID(), total = lines.reduce((sum, l) => sum + l.minor, 0)
    await pool.query(`INSERT INTO invoices(id,number,customer_id,subscription_id,order_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,issued_at,due_at,paid_at)
      VALUES($1,$2,$3,$4,$5,'initial','issued','SAR',2,$6,0,$6,$7,$8,$9,$9,NULL)`, [id, `INV-${id}`, a.customer, a.id, orderId, total, START, END, `${START}T09:00:00Z`])
    for (const [position, l] of lines.entries()) await pool.query(`INSERT INTO invoice_lines(id,invoice_id,position,key,kind,timing,description,quantity,unit_minor,amount_minor,currency,exponent,period_start,period_end,source_revision_id)
      VALUES($1,$2,$3,$4,$5,'now','Line',1,$6,$6,'SAR',2,$7,$8,$9)`, [randomUUID(), id, position, l.key, l.kind, l.minor, START, END, randomUUID()])
    if (status === 'paid') await pool.query("UPDATE invoices SET status='paid',paid_at=$2 WHERE id=$1", [id, `${START}T10:00:00Z`])
    return id
  }
  const apply = (a: Account, revision: string, state = 'active') => pool.query('UPDATE subscriptions SET state=$3,applied_revision_id=$2,renewal_at=$4,revision=revision+1 WHERE id=$1', [a.id, revision, state, END])
  async function running(name: string, total: number) {
    const a = await account(name), revision = await revise(a, 1, { total }), first = await order(a, { quote: revision.quote, target: revision.id, due: total })
    await bill(a, first, [{ key: 'base', kind: 'base', minor: total }]); await apply(a, revision.id)
    return { ...a, revision, first }
  }
  const snapshotOf = async (id: string) => (await pool.query('SELECT snapshot,charge_id FROM subscription_revisions WHERE id=$1', [id])).rows[0]
  const chargeOf = async (id: string) => chargeSchema.parse((await pool.query('SELECT payload FROM charges WHERE id=$1', [id])).rows[0].payload)
  const line = (key: string, kind: string, minor: number, timing: string, over: { ai_topup?: { units: number; usd_rate: string }; period_start?: string; period_end?: string; quantity?: number } = {}) => ({ key, kind, timing, description: key, quantity: 1, amount: money(minor), period_start: START, period_end: END, source_revision_id: randomUUID(), ...over })

  it('gives a sale of applications, users, storage, branches and a balance its charge and its neutral snapshot, and changes no invoice', async () => {
    const a = await account('Full')
    const catalog = randomUUID(), release = randomUUID(), family = randomUUID(), bundle = randomUUID(), terms = randomUUID()
    await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,'v1','published','{}',$2)", [catalog, 'a'.repeat(64)])
    await pool.query("INSERT INTO catalog_releases(id,catalog_version,applications,source_digest,artifact_digest) VALUES($1,'v1','[]','s','a')", [release])
    await pool.query('INSERT INTO commercial_bundles(id) VALUES($1)', [family])
    await pool.query(`INSERT INTO bundle_revisions(id,bundle_id,version,name,description,audience,catalog_release_id,selections,domain_limits,prices,content_digest)
      VALUES($1,$2,1,'Apps','Apps','{}',$3,$4,$5,'[]','x')`, [bundle, family, release, JSON.stringify([{ app_id: 'projects', feature_keys: [] }, { app_id: 'crm', feature_keys: [] }]), JSON.stringify({ 'projects.max_projects': 10 })])
    await pool.query("INSERT INTO customer_terms_revisions(id,customer_id,payload,reason,created_by) VALUES($1,$2,$3,'Deal','t')", [terms, a.customer, JSON.stringify({ limits: { 'projects.max_projects': 25 } })])
    await pool.query("INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,'t','customer_terms.created',$2,'Deal',$3)", [randomUUID(), a.customer, JSON.stringify({ terms_revision_id: terms })])
    const topup = line('ai_topup', 'ai_topup', 2500, 'now', { ai_topup: { units: 666666, usd_rate: '3.750000' } })
    const now = [line('base', 'base', 10000, 'now'), line(`bundle:${bundle}`, 'bundle', 30000, 'now'), line('branch', 'branch', 10000, 'now'), line('users', 'users', 5800, 'now'), line('storage', 'storage', 1000, 'now'), topup]
    const pricing = { plan_revision_id: 'p', bundle_revision_ids: [bundle], base_minor: 10000, bundle_minor: { [bundle]: 30000 }, paid_extra_branches: 2, branch_unit_minor: 5000, paid_users: 2, user_unit_minor: 2900, paid_storage_gb: 10, storage_unit_minor: 100 }
    const revision = await revise(a, 1, { total: 59300, quoted: { lines: [...now, line('base', 'base', 10000, 'renewal')], next_renewal: money(56800) }, sold: { bundle_revision_ids: [bundle], terms_revision_id: terms, extra_branch_count: 3, included_extra_branches: 1, pricing } })
    const placed = await order(a, { quote: revision.quote, target: revision.id, due: 59300 })
    await bill(a, placed, now.map(l => ({ key: l.key, kind: l.kind, minor: l.amount.minor }))); await apply(a, revision.id)
    const plan = (await pool.query('SELECT * FROM plan_revisions WHERE id=$1', [revision.snapshot.plan_revision_id])).rows[0]
    const invoices = async () => [(await pool.query('SELECT * FROM invoices')).rows, (await pool.query('SELECT * FROM invoice_lines ORDER BY position')).rows]
    const before = await invoices()

    await migrateThrough(pool, 100)

    expect(await invoices()).toEqual(before)
    const { snapshot, charge_id } = await snapshotOf(revision.id)
    expect(charge_id).toBe(revision.quote)
    const { quote_id: _quote, ...sold } = revision.snapshot as Record<string, unknown>
    expect(snapshot).toEqual({ ...sold, apps: ['crm', 'projects'], limits: { 'projects.max_projects': 25 }, users: plan.included_users + 2, storage_mb: plan.included_storage_mb + 10240, currency: 'SAR', exponent: 2,
      recurring_minor: 56800, extra_branches_minor: 10000, trial_days: plan.trial_days, sold_as: { id: plan.plan_id, name: plan.name } })
    const charge = await chargeOf(revision.quote)
    expect(charge).toMatchObject({ customer_id: a.customer, subtotal_minor: 59300, tax_minor: 0, total_minor: 59300, recurring_total_minor: 56800, period: { start: START, end: END }, digest: 'd'.repeat(64) })
    expect(charge.lines.map(l => [l.key, l.amount_minor, l.ai_topup])).toEqual(now.map(l => [l.key, l.amount.minor, l.ai_topup]))
    await migrate(pool)
    expect(await invoices()).toEqual(before)
    // Both are what today's code writes and reads, and nothing else.
    const { customer_id: _c, tenant_id: _t, ...neutral } = (await snapshotOf(revision.id)).snapshot
    expect(appliedConfigurationSchema.safeParse({ ...neutral, entitlement: undefined }).error?.issues.map(issue => issue.path)).toEqual([['entitlement']])
    expect((await pool.query('SELECT kind FROM orders')).rows).toEqual([{ kind: 'new' }])
    await expect(pool.query("UPDATE charges SET digest=repeat('0',64)")).rejects.toThrow()
    await expect(pool.query("UPDATE subscription_revisions SET snapshot='{}'")).rejects.toThrow()
    await expect(pool.query('UPDATE orders SET charge_id=$1', [randomUUID()])).rejects.toThrow('order_identity_immutable')
  })

  it('keeps what a quote that owes nothing now showed out of its charge, and reads one stored before users and storage were sold', async () => {
    const trial = await account('Trial'), old = await account('Old')
    const free = await revise(trial, 1, { total: 10000, quoted: { due_now: money(0) } })
    await order(trial, { quote: free.quote, target: free.id, due: 0, payment: 'not_required' })
    // Neither this quote nor the pricing it left names users or storage; the seeded ones do not either.
    const plain = await revise(old, 1, { total: 7000 }); await order(old, { quote: plain.quote, target: plain.id, due: 7000 })
    const plan = (await pool.query('SELECT included_users,included_storage_mb FROM plan_revisions WHERE id=$1', [plain.snapshot.plan_revision_id])).rows[0]
    await migrate(pool)
    expect(await chargeOf(free.quote)).toMatchObject({ lines: [], subtotal_minor: 0, total_minor: 0, recurring_total_minor: 10000, period: { start: START, end: END } })
    expect((await snapshotOf(plain.id)).snapshot).toMatchObject({ users: plan.included_users, storage_mb: plan.included_storage_mb, recurring_minor: 7000, extra_branches_minor: 0 })
  })

  it('names an AI top-up by its kind and keeps a replacement on the charge of the order it replaces', async () => {
    const a = await running('Topped', 10000)
    const bought = await seedQuotedSale(pool, { customer: a.customer, subscription: a.id, total: 2500, quoted: { lines: [line('ai_topup', 'ai_topup', 2500, 'now', { ai_topup: { units: 666666, usd_rate: '3.750000' } })], next_renewal: money(10000) } })
    const first = await order(a, { kind: 'change', quote: bought.quote, target: a.revision.id, expected: a.revision.id, due: 2500, payment: 'awaiting_payment' })
    await pool.query('UPDATE orders SET cancelled=true WHERE id=$1', [first])
    const second = await order(a, { kind: 'change', quote: bought.quote, target: a.revision.id, expected: a.revision.id, due: 2500, payment: 'awaiting_payment', replaces: first })
    const renewal = await order(a, { kind: 'renewal', quote: a.revision.quote, target: a.revision.id, expected: a.revision.id, due: 10000, payment: 'awaiting_payment', replaces: a.first })
    await migrate(pool)
    const kinds = new Map((await pool.query('SELECT id,kind,charge_id FROM orders')).rows.map(r => [r.id, [r.kind, r.charge_id]]))
    expect(kinds).toEqual(new Map([[a.first, ['new', a.revision.quote]], [first, ['ai_topup', bought.quote]], [second, ['ai_topup', bought.quote]], [renewal, ['renewal', a.revision.quote]]]))
  })

  it('reads the same clients, figures, work list and next amount from a migrated database', async () => {
    const now = new Date('2026-12-28T09:00:00Z')
    const running10 = await running('Ten', 10000), running7 = await running('Seven', 7000)
    const pending = await account('Waiting'), target = await revise(pending, 1, { total: 9900 })
    await bill(pending, await order(pending, { quote: target.quote, target: target.id, due: 9900, payment: 'awaiting_payment' }), [{ key: 'base', kind: 'base', minor: 9900 }], 'issued')
    await pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [pending.id, target.id])
    await migrate(pool)
    const { items } = await listClients(pool, new URL('http://x/'), { actor: 7, capabilities: ['vendor.read'] })
    expect(new Map(items.map(c => [c.name, c.subscription_state]))).toEqual(new Map([['Ten', 'active'], ['Seven', 'active'], ['Waiting', 'awaiting_payment']]))
    const figures = await getAnalytics(pool, { from: START, to: '2026-12-28' }, now)
    expect([figures.current.customers.active, figures.current.revenue.mrr]).toEqual([{ available: true, value: 2 }, { available: true, value: money(17000) }])
    expect((await attention(pool, true)).counts).toMatchObject({ subscriptions_active: 2, subscriptions_pending: 1 })
    for (const a of [running10, running7]) {
      await seedPaymentMethod(pool, a.customer, `token_${randomUUID()}`)
      await pool.query('UPDATE subscriptions SET auto_renew_enabled=true,auto_renew_consent_at=$2,revision=revision+1 WHERE id=$1', [a.id, now])
    }
    const sent: { to: string; text: string }[] = []
    const mail = { send: async (m: any) => { sent.push(m); return { accepted: true, provider_message_id: 'p' } } }
    await sendBillingNotices(pool, { now, mail: mail as any, returnOrigin: fixedReturnOrigin('https://liwan.test') })
    for (const [a, amount] of [[running10, '100.00'], [running7, '70.00']] as const) expect(sent.find(m => m.to === `${a.customer}@example.test`)?.text).toContain(amount)
  })

  it('lets no order name the charge of another customer', async () => {
    const mine = await running('Mine', 10_000), other = await running('Other', 20_000)
    await migrate(pool)
    const copy = (charge: string) => pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,expected_applied_revision_id,payment_state,fulfillment_state,effective_at,idempotency_key,request_digest,due_now_minor,currency,exponent)
      SELECT $1::uuid,customer_id,subscription_id,'ai_topup',$2::uuid,target_revision_id,target_revision_id,payment_state,fulfillment_state,effective_at,'copy-'||$2::text,'d',due_now_minor,currency,exponent FROM orders WHERE id=$3`, [randomUUID(), charge, mine.first])
    const unused = async (like: string) => { const id = randomUUID(); await pool.query('INSERT INTO charges(id,customer_id,payload,digest) SELECT $1::uuid,customer_id,payload,digest FROM charges WHERE id=$2', [id, like]); return id }
    await expect(copy(await unused(other.revision.quote))).rejects.toMatchObject({ code: '23503', constraint: 'orders_charge_id_fkey' })
    expect((await copy(await unused(mine.revision.quote))).rowCount).toBe(1)
  })
  it('stops, names the row and changes nothing when an order or a revision cannot be mapped', async () => {
    const refusal = async () => {
      const message = await migrate(pool).then(() => '', (error: Error) => error.message)
      expect((await pool.query('SELECT max(version) AS v FROM schema_migrations')).rows[0].v).toBe(99)
      return message
    }
    const start = async () => { await pool.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public'); await migrateThrough(pool, 99); return account('A') }
    const a = await account('A'), other = await account('B'), theirs = await revise(other, 1, { total: 100 })
    const own = await revise(a, 1, { total: 100 })
    const gone = await order(a, { quote: randomUUID(), target: own.id, due: 100 }), foreign = await order(a, { quote: theirs.quote, target: own.id, due: 100 })
    const missing = await refusal()
    for (const id of [gone, foreign]) expect(missing).toContain(`order ${id}`)

    const b = await start(), wrong = await revise(b, 1, { total: 100 }), differs = await order(b, { quote: wrong.quote, target: wrong.id, due: 99 })
    expect(await refusal()).toContain(`another amount than their quote: ${differs}`)

    const c = await start(), odd = await revise(c, 1, { total: 100, quoted: { due_now: money(101) } })
    expect(await refusal()).toContain(`do not add up: ${odd.quote}`)

    const d = await start(), short = await revise(d, 1, { total: 100, quoted: { lines: [line('base', 'base', 100, 'now', { quantity: undefined })] } })
    expect(await refusal()).toContain(short.quote)

    const reversed = { period_start: END, period_end: START }
    for (const quoted of [{ lines: [line('base', 'base', 100, 'now', reversed)] }, { lines: [line('base', 'base', 60, 'now'), line('user', 'user', 40, 'now', reversed)] }, { lines: [], due_now: money(0), effective_date: END, next_renewal_at: START }]) {
      const f = await start(), backwards = await revise(f, 1, { total: 100, quoted })
      expect(await refusal()).toContain(`ends before it starts: ${backwards.quote}`)
    }

    for (const sold of [{ plan_revision_id: randomUUID() }, { bundle_revision_ids: [randomUUID()] }, { terms_revision_id: randomUUID() }, { pricing: undefined }, { term_end: undefined }]) {
      const e = await start(), bad = await revise(e, 1, { total: 100, sold })
      expect(await refusal(), JSON.stringify(sold)).toContain(`${bad.id} (subscription ${e.id})`)
    }
  }, 30_000)
})
