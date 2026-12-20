import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { clientListSchema, riyadhDate } from '@liwan/commercial-contracts'
import { listClients } from '../commercial/clients.js'
import { uploadReceipt } from '../commercial/receipts.js'
import { recordSalesTransfer } from '../commercial/transfer-review.js'
import { url } from './commercial-helpers.js'
import { agreementStage, type AgreementStage } from './helpers/agreements.js'

vi.mock('../service-nonces.js', async original => ({ ...await original<typeof import('../service-nonces.js')>(), claimServiceNonce: async () => true }))

// The tenants board: what each role receives, whose turn each deal shows and that every figure opens the list it counts.
const suite = url ? describe : describe.skip
suite('the tenants board on PostgreSQL', () => {
  const pool = new Pool({ connectionString: url, max: 12 })
  const tag = `bd${randomUUID().slice(0, 8)}`
  let s: AgreementStage
  let owner: AgreementStage['owner'], sales: AgreementStage['sales'], finance: AgreementStage['owner'], support: AgreementStage['owner'], operations: AgreementStage['owner'], product: AgreementStage['owner']
  const made: Record<string, { id: string; tenant: string; order?: any; draft?: any }> = {}

  async function named(key: string, c: { id: string; tenant: string }, extra: object = {}) {
    await pool.query('UPDATE customers SET name=$2 WHERE id=$1', [c.id, `${tag} ${key}`])
    made[key] = { ...c, ...extra }
  }
  async function recordTransfer(orderId: string) {
    await pool.query("UPDATE billing_settings SET transfer_activation='on_finance_confirm'")
    const invoice = await s.invoiceOf(orderId)
    const { receipt } = await uploadReceipt(pool, { invoice_id: invoice.id, content: Buffer.from(`%PDF-1.7\n${randomUUID()}`), media_type: 'application/pdf', actor: 'account:901' })
    await recordSalesTransfer(pool, { invoice_id: invoice.id, actor: 'account:901', body: { receipt_id: receipt.id, reference: `TRF-${randomUUID().slice(0, 12)}`, amount: Number(invoice.total_minor), value_date: riyadhDate(new Date()) } })
  }

  beforeAll(async () => {
    process.env.LIWAN_PAYMENT_PROVIDER = 'simulator'; process.env.LIWAN_PAYMENT_RETURN_ORIGINS = 'https://liwan.test'
    s = await agreementStage(pool)
    owner = s.owner; sales = s.sales; finance = await s.vendor(['finance']); support = await s.vendor(['support']); operations = await s.vendor(['operations']); product = await s.vendor(['product'])
    await s.setGuide()
    // The owner's turn: a draft under the floor.
    const approval = await s.customer(); await named('approval', approval, { draft: (await s.draft(approval.id, { recurring_minor: 39999 })).body })
    // The seller's turn: a plain draft.
    const plain = await s.customer(); await named('draft', plain, { draft: (await s.draft(plain.id, { apps: ['crm', 'projects'], users: 7, recurring_minor: 150000 })).body })
    // The customer's turn: an issued deal waiting for its payment.
    const unpaid = await s.customer(), sold = await s.sell(unpaid.id); await named('unpaid', unpaid, { order: sold.body.order })
    // Finance's turn: a transfer sales recorded.
    const transfer = await s.customer(), sold2 = await s.sell(transfer.id); await recordTransfer(sold2.body.order.id); await named('transfer', transfer, { order: sold2.body.order })
    // Nobody's turn: a customer that runs, and one in its trial.
    await named('running', await s.running({ recurring_minor: 70000 }))
    const trial = await s.customer(), trialSold = await s.sell(trial.id, { trial_days: 5 }); await s.deliver(trialSold.body.order.id); await named('trial', trial)
  })
  afterAll(async () => { await s?.close(); await pool.end(); delete process.env.LIWAN_PAYMENT_PROVIDER; delete process.env.LIWAN_PAYMENT_RETURN_ORIGINS })

  const list = async (who: typeof owner, query = '') => {
    const answer = await who('GET', `/clients?q=${tag}${query}`)
    expect(answer.status, JSON.stringify(answer.body)).toBe(200)
    return answer.body as ReturnType<typeof clientListSchema.parse>
  }
  const names = (body: { items: { name: string }[] }) => body.items.map(i => i.name.slice(tag.length + 1)).sort()
  const row = (body: { items: any[] }, key: string) => body.items.find(i => i.name === `${tag} ${key}`)

  it('shows each deal its turn from the agreement flow', async () => {
    const body = await list(owner)
    expect(body.total).toBe(6)
    expect(row(body, 'approval').turn).toMatchObject({ stage: 'awaiting_approval', turn: 'owner', next: 'approve', reason: 'below_floor', mine: true })
    expect(row(body, 'draft').turn).toMatchObject({ stage: 'draft', turn: 'seller', next: 'issue', mine: false })
    expect(row(body, 'unpaid').turn).toMatchObject({ turn: 'customer', next: 'pay', mine: false })
    expect(row(body, 'transfer').turn).toMatchObject({ turn: 'finance', next: 'review_transfer', mine: true })
    expect(row(body, 'running').turn).toMatchObject({ stage: 'active', turn: 'system' })
    expect(row(body, 'trial').turn).toMatchObject({ turn: 'system', reason: 'trial' })
    expect(row(body, 'trial')).toMatchObject({ subscription_state: 'trial' })
    expect(row(body, 'running')).toMatchObject({ subscription_state: 'active', apps: ['crm'], users: 3, storage_mb: 10240 })
    expect(row(body, 'draft')).toMatchObject({ subscription_state: null, apps: ['crm', 'projects'], users: 7 })
  })

  it('gives the owner and sales the money, the sellers, the turns and the amount due', async () => {
    const invoice = await s.invoiceOf(made.unpaid!.order.id)
    const owed = { currency: invoice.currency, exponent: invoice.exponent, minor: Number(invoice.total_minor) }
    for (const who of [owner, sales]) {
      const body = await list(who)
      expect(row(body, 'running')).toMatchObject({ agreed: { amount: { currency: 'SAR', exponent: 2, minor: 70000 }, cadence: { unit: 'month', count: 1 } }, due: null, seller: { id: sales.account } })
    }
    expect(row(await list(owner), 'unpaid').due).toEqual(owed)
    // Whoever reads agreements saw their whole flow before, so sales follows up a customer who has not paid and the invoice it owes.
    expect(row(await list(sales), 'unpaid')).toMatchObject({ turn: { turn: 'customer', next: 'pay' }, due: owed })
  })

  // What each role receives of a deal's workflow, by the audiences the attention list uses. `turns` names the rows that carry a turn, `terms` those whose terms of an unissued deal show.
  const MATRIX: [string, () => typeof owner, { turns: string[]; terms: boolean; seller: boolean; money: boolean; figures: string[] }][] = [
    ['owner', () => owner, { turns: ['approval', 'draft', 'running', 'transfer', 'trial', 'unpaid'], terms: true, seller: true, money: true, figures: ['owing', 'renewals', 'trials_ending', 'waiting_for_me'] }],
    ['sales', () => sales, { turns: ['approval', 'draft', 'running', 'transfer', 'trial', 'unpaid'], terms: true, seller: true, money: true, figures: ['owing', 'renewals', 'trials_ending', 'waiting_for_me'] }],
    ['finance', () => finance, { turns: ['running', 'transfer', 'trial', 'unpaid'], terms: false, seller: false, money: true, figures: ['owing', 'renewals', 'trials_ending', 'waiting_for_me'] }],
    ['support', () => support, { turns: [], terms: false, seller: false, money: false, figures: ['renewals', 'trials_ending'] }],
    ['operations', () => operations, { turns: [], terms: false, seller: false, money: false, figures: ['renewals', 'trials_ending'] }],
    ['product', () => product, { turns: [], terms: false, seller: false, money: false, figures: ['renewals', 'trials_ending'] }],
  ]
  it.each(MATRIX)('gives %s the workflow of the deals it is an audience of and nothing of the others', async (_name, who, expected) => {
    const body = await list(who(), '&figures=1')
    expect(body.items.filter(i => i.turn).map(i => i.name.slice(tag.length + 1)).sort()).toEqual(expected.turns)
    // The terms of a deal still being made, and the one in force: an unissued draft shows its applications and capacity only to those who read deals.
    expect(row(body, 'draft')).toMatchObject(expected.terms ? { apps: ['crm', 'projects'], users: 7 } : { apps: [], users: null })
    expect(row(body, 'running')).toMatchObject({ apps: ['crm'], users: 3, storage_mb: 10240 })
    for (const item of body.items) expect(item.seller !== undefined).toBe(expected.seller)
    for (const item of body.items) expect(item.agreed !== undefined).toBe(expected.money)
    expect(Object.keys(body.figures!).sort()).toEqual(expected.figures)
    // A turn filter is for those who see turns at all; the rest are told so.
    expect((await who()('GET', '/clients?turn=system')).status).toBe(expected.turns.length ? 200 : 403)
    expect((await who()('GET', '/clients?turn=me')).status).toBe(expected.turns.length || expected.figures.includes('waiting_for_me') ? 200 : 403)
    // The applications a reader can filter by are those of the deals it reads.
    expect(body.facets.apps.includes('projects')).toBe(expected.terms)
    if (!expected.money) expect(JSON.stringify(body)).not.toMatch(/"minor"|"currency"|"exponent"/)
    for (const reason of ['below_floor', 'no_guide_price', 'ai_above_default', 'returned', 'transfer_rejected', 'refunded']) if (!expected.turns.includes('approval')) expect(JSON.stringify(body)).not.toContain(reason)
  })

  it('counts what is waiting for each reader by the turns that reader sees and owns', async () => {
    for (const [who, turns] of [[owner, ['approval', 'transfer']], [sales, ['draft']], [finance, ['transfer']]] as const) {
      const body = await list(who, '&figures=1')
      expect(body.figures!.waiting_for_me).toBe((await who('GET', '/clients?turn=me')).body.total)
      expect(names(await list(who, '&turn=me'))).toEqual([...turns])
    }
    // The seller sees the transfer and the approval turns and none is hers; only the deals she wrote and has to issue count.
    expect(names(await list(sales, '&turn=finance'))).toEqual(['transfer'])
    expect(names(await list(sales, '&turn=owner'))).toEqual(['approval'])
  })

  it('refuses the filters a role may not use, and the seller filter outside the deal makers', async () => {
    expect((await finance('GET', '/clients?seller=1')).status).toBe(403)
    expect((await support('GET', '/clients?sort=amount')).status).toBe(403)
    expect((await support('GET', `/clients?seller=${sales.account}`)).status).toBe(403)
    expect((await operations('GET', '/clients?turn=owing')).status).toBe(403)
  })

  it('filters by whose turn it is, and "me" is the reader\'s own', async () => {
    expect(names(await list(owner, '&turn=owner'))).toEqual(['approval'])
    expect(names(await list(owner, '&turn=seller'))).toEqual(['draft'])
    expect(names(await list(owner, '&turn=customer'))).toEqual(['unpaid'])
    expect(names(await list(owner, '&turn=owing'))).toEqual(['unpaid'])
    expect(names(await list(finance, '&turn=owing'))).toEqual(['unpaid'])
    expect(names(await list(sales, '&turn=owing'))).toEqual(['unpaid'])
    expect(names(await list(owner, '&turn=finance'))).toEqual(['transfer'])
    expect(names(await list(owner, '&turn=system'))).toEqual(['running', 'trial'])
    // The owner approves and bills; sales waits for the deals it wrote and nothing else.
    expect(names(await list(owner, '&turn=me'))).toEqual(['approval', 'transfer'])
    expect(names(await list(sales, '&turn=me'))).toEqual(['draft'])
    expect(names(await list(finance, '&turn=me'))).toEqual(['transfer'])
    // A row under a turn filter shows the deal that matches it.
    expect(row(await list(owner, '&turn=owner'), 'approval').turn.turn).toBe('owner')
  })

  it('filters by seller, application and the days until the next date', async () => {
    expect(names(await list(owner, `&seller=${sales.account}`))).toEqual(['approval', 'draft', 'running', 'transfer', 'trial', 'unpaid'])
    expect(names(await list(owner, `&seller=${owner.account}`))).toEqual([])
    expect(names(await list(owner, '&app=projects'))).toEqual(['draft'])
    expect(names(await list(owner, '&state=trial&ends=7'))).toEqual(['trial'])
    expect(names(await list(owner, '&ends=7'))).toEqual(['trial'])
    expect(names(await list(owner, '&ends=90'))).toEqual(['running', 'trial'])
    const body = await list(owner)
    expect(body.facets.apps).toEqual(expect.arrayContaining(['crm', 'projects']))
    expect(body.facets.sellers).toContainEqual({ id: sales.account, display_name: 'Test vendor' })
  })

  it('sorts by the next date and by the agreed amount, and pages the sorted list', async () => {
    expect((await list(owner, '&sort=next')).items.filter(i => i.renewal_at).map(i => i.name.slice(tag.length + 1))).toEqual(['trial', 'running'])
    expect((await list(owner, '&sort=-next')).items.filter(i => i.renewal_at).map(i => i.name.slice(tag.length + 1))).toEqual(['running', 'trial'])
    const up = (await list(owner, '&sort=amount')).items.filter(i => i.agreed).map(i => i.agreed!.amount.minor)
    expect(up).toEqual([...up].sort((a, b) => a - b))
    expect((await list(owner, '&sort=-amount')).items.filter(i => i.agreed)[0]!.name).toBe(`${tag} draft`)
    const all = (await owner('GET', '/clients?sort=amount')).body, second = (await owner('GET', '/clients?sort=amount&page=2')).body
    expect(second.total).toBe(all.total)
    expect(all.items.length).toBeLessThanOrEqual(25)
    expect((await owner('GET', '/clients?sort=bogus')).status).toBe(422)
    expect((await owner('GET', '/clients?ends=8')).status).toBe(422)
    expect((await owner('GET', '/clients?turn=nobody')).status).toBe(422)
    expect((await owner('GET', '/clients?app=x;y')).status).toBe(422)
  })

  it('counts each figure over all customers as the list it opens', async () => {
    const { figures } = (await owner('GET', '/clients?figures=1')).body
    const total = async (query: string) => (await owner('GET', `/clients?${query}`)).body.total
    expect(figures.waiting_for_me).toBe(await total('turn=me'))
    expect(figures.owing.count).toBe(await total('turn=owing'))
    expect(figures.trials_ending).toBe(await total('state=trial&ends=7'))
    expect(figures.renewals).toBe(await total('state=active&ends=30'))
    expect(figures.waiting_for_me).toBeGreaterThanOrEqual(2)
    expect(figures.trials_ending).toBeGreaterThanOrEqual(1)
    // The sum of what customers owe is one figure per currency, over every customer and not the page: it equals the amounts due of the list it opens, page by page.
    const due: Record<string, number> = {}
    for (let page = 1; page <= Math.ceil(figures.owing.count / 25); page++)
      for (const item of (await owner('GET', `/clients?turn=owing&page=${page}`)).body.items) due[item.due.currency] = (due[item.due.currency] ?? 0) + item.due.minor
    expect(Object.fromEntries(figures.owing.amounts.map((a: any) => [a.currency, a.minor]))).toEqual(due)
    expect(figures.owing.amounts.length).toBeGreaterThanOrEqual(1)
    expect(clientListSchema.safeParse((await owner('GET', '/clients?figures=1')).body).success).toBe(true)
    expect((await owner('GET', '/clients?figures=2')).status).toBe(422)
  })

  it('counts the active customers of the list it shows, and the link to them lists exactly those', async () => {
    const all = (await owner('GET', `/clients?q=${tag}`)).body
    expect(all.active).toBe(1)
    expect((await owner('GET', `/clients?q=${tag}&state=active`)).body).toMatchObject({ total: all.active, active: all.active })
    expect((await owner('GET', `/clients?q=${tag}&state=trial`)).body).toMatchObject({ total: 1, active: 0 })
  })

  it('shows one date for one thing: the day a trial ends or a deal renews is the one the turn names', async () => {
    const body = await list(owner)
    for (const key of ['trial', 'running']) {
      const { renewal_at, turn } = row(body, key)
      expect(renewal_at, key).toMatch(/^\d{4}-\d{2}-\d{2}$/)
      expect(turn.on, key).toBe(renewal_at)
    }
    // The trial ends on the day it was sold for, counted in Riyadh days.
    const ends = (await pool.query("SELECT (trial_ends_at AT TIME ZONE 'Asia/Riyadh')::date::text AS day FROM subscriptions WHERE customer_id=$1", [made.trial!.id])).rows[0].day
    expect(row(body, 'trial').renewal_at).toBe(ends)
  })

  it('names every application of the board in both languages from the release catalog the console reads', async () => {
    const { facets } = await list(owner)
    const releases = (await support('GET', '/catalog/releases')).body.items as { applications: { id: string; name_ar: string; name_en: string }[] }[]
    const named = new Map(releases.flatMap(release => release.applications).map(app => [app.id, app]))
    expect(facets.apps.length).toBeGreaterThan(0)
    for (const id of facets.apps) expect(named.get(id), id).toMatchObject({ name_ar: expect.stringMatching(/\S/), name_en: expect.stringMatching(/\S/) })
  })

  it('moves a deal to the next hand as soon as it moves, with nothing kept from before', async () => {
    const before = await list(owner, '&turn=customer')
    expect(names(before)).toEqual(['unpaid'])
    await s.pay(made.unpaid!.order.id)
    expect(names(await list(owner, '&turn=customer'))).toEqual([])
    expect(names(await list(owner, '&turn=owing'))).toEqual([])
  })

  it('asks the database for a fixed number of statements however many rows it shows', async () => {
    let statements = 0
    const counted = new Proxy(pool, { get: (target, key) => key === 'query' ? (...args: unknown[]) => { statements++; return (target.query as any)(...args) } : (target as any)[key] }) as Pool
    const read = async (q: string) => { statements = 0; await listClients(counted, new URL(`http://x/?q=${q}`), { actor: 1, capabilities: ['vendor.read', 'vendor.subscriptions.manage'] }); return statements }
    const one = await read(`${tag}%20running`), many = await read(tag)
    expect(many).toBe(one)
  })
})
