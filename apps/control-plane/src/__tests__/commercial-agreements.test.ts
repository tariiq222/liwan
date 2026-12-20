import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { agreementIssueAnswerSchema, agreementListSchema, agreementSchema, customerAgreementAnswerSchema } from '@liwan/commercial-contracts'
import { attention } from '../commercial/attention.js'
import { appliedAgreement, scheduledAgreement } from '../commercial/agreement-records.js'
import { url } from './commercial-helpers.js'
import { agreementStage, type AgreementStage } from './helpers/agreements.js'

// The database dates a signed request by its own clock, which the days these tests set do not move. Replays are refused in service-nonces' own tests.
vi.mock('../service-nonces.js', async original => ({ ...await original<typeof import('../service-nonces.js')>(), claimServiceNonce: async () => true }))

// Every case goes through the signed HTTP routes. Amounts are halalas, and the dates are Riyadh days.
const suite = url ? describe : describe.skip
suite('agreements', () => {
  const pool = new Pool({ connectionString: url, max: 12 })
  let s: AgreementStage
  const day = (date: string) => s.day(date), renewed = (customerId: string) => s.renewed(customerId)
  const stepsOf = (customerId: string) => s.stepsOf(customerId), ordersOf = (customerId: string) => s.ordersOf(customerId), statusOf = (id: string) => s.statusOf(id)

  beforeAll(async () => {
    process.env.LIWAN_PAYMENT_PROVIDER = 'simulator'; process.env.LIWAN_PAYMENT_RETURN_ORIGINS = 'https://liwan.test'
    s = await agreementStage(pool)
  })
  beforeEach(async () => { vi.useFakeTimers({ toFake: ['Date'], now: new Date() }); await s.setGuide() })
  afterEach(() => { vi.useRealTimers(); vi.unstubAllEnvs() })
  afterAll(async () => { await s?.close(); await pool.end(); delete process.env.LIWAN_PAYMENT_PROVIDER; delete process.env.LIWAN_PAYMENT_RETURN_ORIGINS })

  describe('money', () => {
    it('bills a first deal its cycle and its setup fee, and starts the period on the day it is paid', async () => {
      const c = await s.customer()
      await day('2027-03-01')
      const sold = await s.sell(c.id, { setup_fee_minor: 100000 })
      expect(sold.status, JSON.stringify(sold.body)).toBe(201)
      agreementIssueAnswerSchema.parse(sold.body)
      const order = sold.body.order
      expect(order).toMatchObject({ kind: 'new', payment_state: 'awaiting_payment', due_now: { minor: 150000 } })
      expect(await s.amounts(order.id)).toEqual([{ kind: 'base', minor: 50000 }, { kind: 'onboarding', minor: 100000 }])
      await day('2027-03-15')
      await s.pay(order.id); await s.deliver(order.id)
      expect(await s.subscription(c.id)).toMatchObject({ state: 'active', renews: '2027-04-15' })
      expect(await statusOf(sold.body.agreement.id)).toBe('active')
      await day('2027-04-15')
      const { orders: [renewal] } = await renewed(c.id)
      expect(await s.amounts(renewal.id)).toEqual([{ kind: 'base', minor: 50000 }])
      expect(await s.row("SELECT period_start::text AS a,period_end::text AS b FROM renewals WHERE order_id=$1", renewal.id)).toEqual({ a: '2027-04-15', b: '2027-05-15' })
    })

    it('asks nothing during a trial, then the cycle and the setup fee seven days before it ends', async () => {
      const c = await s.customer()
      await day('2027-03-01')
      const sold = await s.sell(c.id, { trial_days: 14, setup_fee_minor: 100000 })
      expect(sold.body.order).toMatchObject({ payment_state: 'not_required', due_now: { minor: 0 } })
      expect(await s.invoiceOf(sold.body.order.id)).toBeUndefined()
      await s.deliver(sold.body.order.id)
      expect(await s.subscription(c.id)).toMatchObject({ state: 'trialing', renews: '2027-03-15' })
      await day('2027-03-07'); expect((await renewed(c.id)).orders).toEqual([])
      await day('2027-03-08')
      const { orders: [first] } = await renewed(c.id)
      expect(first.due_now_minor).toBe('150000')
      expect(await s.amounts(first.id)).toEqual([{ kind: 'base', minor: 50000 }, { kind: 'onboarding', minor: 100000 }])
      await s.pay(first.id); await s.rollOver()
      expect(await s.subscription(c.id)).toMatchObject({ state: 'active', renews: '2027-04-15' })
      await day('2027-04-15')
      expect(await s.amounts((await renewed(c.id)).orders[1].id)).toEqual([{ kind: 'base', minor: 50000 }])
    })

    it('reissues the open first invoice when the deal changes inside the trial', async () => {
      const c = await s.customer()
      await day('2027-03-01')
      const sold = await s.sell(c.id, { trial_days: 14, setup_fee_minor: 100000 })
      await s.deliver(sold.body.order.id)
      await day('2027-03-08')
      const { orders: [first] } = await renewed(c.id)
      const changed = await s.sell(c.id, { recurring_minor: 80000, setup_fee_minor: 100000, users: 5 })
      expect(changed.status, JSON.stringify(changed.body)).toBe(201)
      expect(changed.body.order).toMatchObject({ kind: 'change', payment_state: 'not_required', due_now: { minor: 0 } })
      await s.deliver(changed.body.order.id)
      const open = (await renewed(c.id)).orders.filter(o => !o.cancelled)
      expect(open).toHaveLength(1)
      expect(open[0].id).not.toBe(first.id)
      expect(await s.amounts(open[0].id)).toEqual([{ kind: 'base', minor: 80000 }, { kind: 'onboarding', minor: 100000 }])
      expect((await s.invoiceOf(first.id)).status).toBe('void')
    })

    it('bills an increase for the days left, half up, and applies it once paid', async () => {
      await day('2027-03-01')
      const c = await s.running()
      await day('2027-03-21')
      const up = await s.sell(c.id, { recurring_minor: 80000, users: 5 })
      expect(up.status, JSON.stringify(up.body)).toBe(201)
      expect(up.body.order).toMatchObject({ kind: 'change', due_now: { minor: 10645 } })
      expect((await appliedAgreement(pool as never, (await s.subscription(c.id)).id))!.id).toBe(c.agreement.id)
      await s.pay(up.body.order.id); await s.deliver(up.body.order.id)
      expect([await statusOf(c.agreement.id), await statusOf(up.body.agreement.id)]).toEqual(['superseded', 'active'])
      expect((await s.subscription(c.id)).renews).toBe('2027-04-01')
      await day('2027-04-01')
      expect(await s.amounts((await renewed(c.id)).orders[0].id)).toEqual([{ kind: 'base', minor: 80000 }])
    })

    it('bills the whole rise before the paid period starts', async () => {
      const c = await s.customer()
      await day('2027-03-01')
      await s.deliver((await s.sell(c.id, { trial_days: 14 })).body.order.id)
      await day('2027-03-08')
      const { orders: [first] } = await renewed(c.id)
      await s.pay(first.id); await s.rollOver()
      const up = await s.sell(c.id, { recurring_minor: 80000 })
      expect(up.body.order, JSON.stringify(up.body)).toMatchObject({ kind: 'change', due_now: { minor: 30000 } })
    })

    it('renews a yearly deal at the same amount for a whole year', async () => {
      await day('2026-12-21')
      const c = await s.running({ cadence: { unit: 'year', count: 1 }, recurring_minor: 960000 })
      expect((await s.subscription(c.id)).renews).toBe('2027-12-21')
      await day('2027-12-21')
      const { orders: [renewal] } = await renewed(c.id)
      expect(renewal.due_now_minor).toBe('960000')
      expect(await s.row('SELECT period_end::text AS b FROM renewals WHERE order_id=$1', renewal.id)).toEqual({ b: '2028-12-21' })
    })

    it('never reprices a renewal from the guide', async () => {
      await day('2027-03-01')
      const c = await s.running()
      await s.setGuide(s.guide({ guide_minor: 900000, floor_minor: 900000 }))
      await day('2027-04-01')
      expect((await renewed(c.id)).orders[0].due_now_minor).toBe('50000')
    })
  })

  describe('a change that takes something away', () => {
    it.each([
      ['a lower amount', { recurring_minor: 45000 }], ['fewer users', { users: 2 }], ['less storage', { storage_mb: 5120 }],
      ['another application in place of the sold one', { apps: ['projects'] }], ['another cadence', { cadence: { unit: 'year' as const, count: 1 }, recurring_minor: 900000 }],
    ])('refuses %s now', async (_name, over) => {
      const c = await s.running()
      const answer = await s.sell(c.id, over)
      expect(answer).toMatchObject({ status: 422, body: { code: 'change_starts_at_renewal' } })
      expect(await ordersOf(c.id)).toHaveLength(1)
    })
    it('schedules it for the renewal day with no order, and keeps what runs', async () => {
      const c = await s.running()
      const answer = await s.sell(c.id, { recurring_minor: 45000, starts: 'renewal' })
      expect(answer).toMatchObject({ status: 201, body: { order: null, agreement: { status: 'issued' } } })
      const sub = await s.subscription(c.id)
      expect((await scheduledAgreement(pool as never, sub.id))!.id).toBe(answer.body.agreement.id)
      expect((await appliedAgreement(pool as never, sub.id))!.id).toBe(c.agreement.id)
      expect(await ordersOf(c.id)).toHaveLength(1)
      expect(await stepsOf(c.id)).toContain('agreement.scheduled')
      const back = await s.sales('POST', `/agreements/${answer.body.agreement.id}/withdraw`, { edit_revision: 1, reason: 'Customer stayed' })
      expect(back).toMatchObject({ status: 200, body: { status: 'withdrawn' } })
    })
    it('refuses a first deal that waits for a renewal', async () => {
      expect(await s.draft((await s.customer()).id, { starts: 'renewal' })).toMatchObject({ status: 422, body: { code: 'invalid', field: 'starts' } })
    })
  })

  describe('drafts and approval', () => {
    it('lists, reads and edits a draft, and refuses a stale edit and a second open agreement', async () => {
      const c = await s.customer(), made = await s.draft(c.id)
      expect(made.status).toBe(201); agreementSchema.parse(made.body)
      expect(made.body).toMatchObject({ status: 'draft', guide_minor: 60000, floor_minor: 40000, needs_approval: false, seller: { id: s.sales.account } })
      expect(await s.draft(c.id)).toMatchObject({ status: 409, body: { code: 'agreement_open' } })
      const edited = await s.sales('PATCH', `/agreements/${made.body.id}`, { edit_revision: 1, terms: s.terms({ users: 4 }) })
      expect(edited).toMatchObject({ status: 200, body: { edit_revision: 2, guide_minor: 63000 } })
      expect(await s.sales('PATCH', `/agreements/${made.body.id}`, { edit_revision: 1, terms: s.terms() })).toMatchObject({ status: 409, body: { code: 'revision_conflict' } })
      const list = await s.sales('GET', `/agreements?customer_id=${c.id}`)
      expect(agreementListSchema.parse(list.body)).toMatchObject({ total: 1, items: [{ id: made.body.id }] })
      expect((await s.sales('GET', '/agreements?status=nope')).status).toBe(422)
      expect((await s.sales('GET', `/agreements/${randomUUID()}`)).status).toBe(404)
    })
    it('needs the owner under the floor, or while an item has no guide price; any edit clears the approval', async () => {
      const c = await s.customer(), made = await s.draft(c.id, { recurring_minor: 39999 })
      expect(made.body.needs_approval).toBe(true)
      expect(await s.issue(made.body)).toMatchObject({ status: 409, body: { code: 'approval_required' } })
      const approve = (a: any) => s.owner('POST', `/agreements/${a.id}/approve`, { edit_revision: a.edit_revision, digest: a.digest, reason: 'First customer' })
      const approved = await approve(made.body)
      expect(approved).toMatchObject({ status: 200, body: { approval: { by: { id: s.owner.account } } } })
      const edited = await s.sales('PATCH', `/agreements/${made.body.id}`, { edit_revision: 1, terms: s.terms({ recurring_minor: 39998 }) })
      expect(edited.body.approval).toBeNull()
      expect(await s.issue(edited.body)).toMatchObject({ status: 409, body: { code: 'approval_required' } })
      expect(await s.owner('POST', `/agreements/${made.body.id}/approve`, { edit_revision: 2, digest: made.body.digest, reason: 'Stale terms' })).toMatchObject({ status: 409, body: { code: 'revision_conflict' } })
      await approve(edited.body)
      expect((await s.issue(edited.body)).status).toBe(201)

      await s.setGuide([])
      const other = await s.draft((await s.customer()).id, { recurring_minor: 9000000 })
      expect(other.body).toMatchObject({ needs_approval: true, guide_minor: null, floor_minor: null })
    })
    it('lists a draft that waits for the owner only to whoever may approve it, until it is approved', async () => {
      const c = await s.customer(), made = await s.draft(c.id, { recurring_minor: 39999 }), path = `/attention?customer_id=${c.id}`
      const shown = async (who = s.owner) => (await who('GET', path)).body.items.filter((i: any) => i.kind === 'agreement_approval')
      expect(await shown()).toEqual([expect.objectContaining({ customer_id: c.id, name: 'Agreement customer', agreement_id: made.body.id, detail: null })])
      expect(await shown(s.sales)).toEqual([])
      expect((await attention(pool, true, c.id)).items.map(i => i.kind)).not.toContain('agreement_approval')
      await s.owner('POST', `/agreements/${made.body.id}/approve`, { edit_revision: 1, digest: made.body.digest, reason: 'First customer' })
      expect(await shown()).toEqual([])
      const other = await s.customer(); await s.draft(other.id)
      expect((await s.owner('GET', `/attention?customer_id=${other.id}`)).body.items.map((i: any) => i.kind)).not.toContain('agreement_approval')
    })
    it('asks for approval again at the issue when the floor rose meanwhile', async () => {
      const made = await s.draft((await s.customer()).id)
      await s.setGuide(s.guide({ guide_minor: 70000, floor_minor: 70000 }))
      expect(await s.issue(made.body)).toMatchObject({ status: 409, body: { code: 'approval_required' } })
    })
    it.each([
      ['an application the release does not hold', { apps: ['nothing'] }, 'unknown_app'], ['a platform part as an application', { apps: ['core'] }, 'app_not_sellable'],
      ['a release that does not exist', { catalog_release_id: randomUUID() }, 'release_missing'], ['another currency', { currency: 'USD' }, 'currency_mismatch'],
    ])('refuses %s', async (_name, over, code) => {
      expect(await s.draft((await s.customer()).id, over)).toMatchObject({ status: 422, body: { code } })
    })
    it('refuses to issue with nobody to invite, or an end that came too close', async () => {
      const c = await s.customer()
      await day('2027-03-01')
      const past = await s.draft(c.id, { term_months: null, end_date: '2027-04-10' })
      await day('2027-03-20')
      expect(await s.issue(past.body)).toMatchObject({ status: 422, body: { code: 'agreement_end_too_early', field: 'end_date' } })
      // Several tenants share the runtime, and this one has no workspace yet to invite its manager from.
      vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
      await pool.query('UPDATE customers SET admin_login=NULL WHERE id=$1', [c.id])
      const edited = await s.sales('PATCH', `/agreements/${past.body.id}`, { edit_revision: 1, terms: s.terms() })
      expect(await s.issue(edited.body)).toMatchObject({ status: 422, body: { code: 'admin_login_required' } })
      expect(await statusOf(past.body.id)).toBe('draft')
      expect(await ordersOf(c.id)).toEqual([])
    })
  })

  describe('authorization', () => {
    it('lets only the owner approve, with a fresh step-up, before the body is read', async () => {
      const made = await s.draft((await s.customer()).id, { recurring_minor: 1 }), path = `/agreements/${made.body.id}/approve`
      for (const roles of [['sales_manager'], ['sales_manager', 'product', 'finance', 'operations', 'support']] as const) {
        const account = await s.vendor(roles)
        expect(await account('POST', path, undefined, '{not json')).toMatchObject({ status: 403, body: { code: 'forbidden' } })
      }
      const stale = await s.vendor(['owner'], false)
      expect(await stale('POST', path, undefined, '{not json')).toMatchObject({ status: 403, body: { code: 'step_up_required' } })
    })
    it.each([['finance'], ['product'], ['operations'], ['support']] as const)('gives %s no agreement and no guide price', async role => {
      const account = await s.vendor([role]), id = randomUUID()
      for (const [method, path] of [['GET', '/agreements'], ['POST', '/agreements'], ['GET', `/agreements/${id}`], ['PATCH', `/agreements/${id}`], ['POST', `/agreements/${id}/issue`], ['POST', `/agreements/${id}/withdraw`], ['GET', '/guide-prices']] as const)
        expect(await account(method, path, undefined, method === 'GET' ? '' : '{not json'), `${method} ${path}`).toMatchObject({ status: 403 })
    })
    it('lets pricing set the guide with a fresh step-up, and sales only read it', async () => {
      expect((await s.sales('GET', '/guide-prices')).body.total).toBe(10)
      expect((await s.sales('PUT', '/guide-prices', undefined, '{not json')).status).toBe(403)
      expect(await (await s.vendor(['product'], false))('PUT', '/guide-prices', undefined, '{not json')).toMatchObject({ status: 403, body: { code: 'step_up_required' } })
      const product = await s.vendor(['product'])
      expect(await product('PUT', '/guide-prices', { items: s.guide().slice(0, 2), reason: 'Two items' })).toMatchObject({ status: 200, body: { total: 2 } })
      expect((await s.row("SELECT metadata FROM audit_events WHERE action='guide_prices.updated' ORDER BY created_at DESC LIMIT 1")).metadata).toMatchObject({ before: expect.any(Array), after: expect.any(Array) })
    })
    it('shows the tenant its own agreement and nothing behind the price', async () => {
      const c = await s.running(), other = await s.customer()
      const up = await s.sell(c.id, { recurring_minor: 80000 })
      const own = await s.tenant(c.tenant, '/v1/customer/agreement')
      expect(own.status).toBe(200)
      expect(customerAgreementAnswerSchema.parse(own.body)).toMatchObject({ active: { id: c.agreement.id, recurring_minor: 50000 }, pending: { id: up.body.agreement.id, recurring_minor: 80000 } })
      expect(JSON.stringify(own.body)).not.toMatch(/guide|floor|seller|approv|digest/)
      expect((await s.tenant(other.tenant, '/v1/customer/agreement')).body).toEqual({ active: null, pending: null })
      expect((await s.tenant(c.tenant, '/v1/customer/agreement', ['billing.read'])).status).toBe(403)
      await s.draft(other.id)
      expect((await s.tenant(other.tenant, '/v1/customer/agreement')).body.pending).toBeNull()
    })
    it('writes no guide price and no floor in the process log', async () => {
      const c = await s.customer(), made = await s.draft(c.id, { recurring_minor: 100 })
      await s.owner('POST', `/agreements/${made.body.id}/approve`, { edit_revision: 1, digest: made.body.digest, reason: 'Approved as asked' })
      await s.issue(made.body)
      expect(await stepsOf(c.id)).toEqual(['agreement.created', 'agreement.approved', 'agreement.issued'])
      expect(JSON.stringify((await pool.query("SELECT * FROM audit_events WHERE step LIKE 'agreement.%'")).rows)).not.toMatch(/guide|floor/)
    })
  })

  describe('one at a time', () => {
    it('answers a lost issue again, and refuses the key for anything else', async () => {
      const c = await s.customer(), made = await s.draft(c.id), key = randomUUID()
      const first = await s.issue(made.body, key), again = await s.issue(made.body, key)
      expect([first.status, again.status]).toEqual([201, 200])
      expect(again.body).toEqual({ ...first.body, replay: true })
      expect(await s.issue({ ...made.body, edit_revision: 2 }, key)).toMatchObject({ status: 409, body: { code: 'idempotency_conflict' } })
      expect(await s.issue(made.body)).toMatchObject({ status: 409, body: { code: 'agreement_not_draft' } })
      expect(await ordersOf(c.id)).toHaveLength(1)
    })
    it('creates one order for two issues at once, with the same key or two', async () => {
      for (const keys of [[randomUUID(), randomUUID()], Array(2).fill(randomUUID())]) {
        const c = await s.customer(), made = await s.draft(c.id)
        const answers = await Promise.all(keys.map(key => s.issue(made.body, key)))
        expect(answers.map(a => a.status).sort()).toEqual(keys[0] === keys[1] ? [200, 201] : [201, 409])
        expect(await ordersOf(c.id)).toHaveLength(1)
        expect((await pool.query('SELECT 1 FROM invoices WHERE customer_id=$1', [c.id])).rowCount).toBe(1)
      }
    })
    it('lets an issue or an edit win, never both', async () => {
      for (let i = 0; i < 4; i++) {
        const c = await s.customer(), made = await s.draft(c.id)
        const [issued, edited] = await Promise.all([s.issue(made.body), s.sales('PATCH', `/agreements/${made.body.id}`, { edit_revision: 1, terms: s.terms({ recurring_minor: 90000 }) })])
        const won = issued.status === 201
        expect([issued.status, edited.status]).toEqual(won ? [201, 409] : [409, 200])
        expect((await ordersOf(c.id)).map(o => o.due_now_minor)).toEqual(won ? ['50000'] : [])
      }
    })
    it('issues an approved deal, or refuses the one whose approval has not landed', async () => {
      const c = await s.customer(), made = await s.draft(c.id, { recurring_minor: 100 })
      const [issued, approved] = await Promise.all([s.issue(made.body), s.owner('POST', `/agreements/${made.body.id}/approve`, { edit_revision: 1, digest: made.body.digest, reason: 'Approved as asked' })])
      expect(approved.status).toBe(200)
      expect([201, 409]).toContain(issued.status)
      expect(await ordersOf(c.id)).toHaveLength(issued.status === 201 ? 1 : 0)
    })
    it('withdraws an unpaid deal with its invoice, and the customer can be sold another', async () => {
      const c = await s.customer(), sold = await s.sell(c.id), { agreement, order } = sold.body
      expect((await s.sales('POST', `/agreements/${agreement.id}/withdraw`, { edit_revision: 1, reason: 'no' })).status).toBe(422)
      const back = await s.sales('POST', `/agreements/${agreement.id}/withdraw`, { edit_revision: 1, reason: 'Customer changed its mind' })
      expect(back, JSON.stringify(back.body)).toMatchObject({ status: 200, body: { status: 'withdrawn' } })
      expect((await s.invoiceOf(order.id)).status).toBe('void')
      expect(await s.sales('POST', `/agreements/${agreement.id}/withdraw`, { edit_revision: 1, reason: 'Once more' })).toMatchObject({ status: 409, body: { code: 'agreement_not_issued' } })
      expect((await s.sell(c.id, { recurring_minor: 70000 })).body.order).toMatchObject({ kind: 'new', due_now: { minor: 70000 } })
    })
    it('refuses to withdraw what was paid, also when the payment lands at the same time', async () => {
      const c = await s.customer(), sold = await s.sell(c.id), { agreement, order } = sold.body
      await s.pay(order.id)
      const withdraw = (id: string) => s.sales('POST', `/agreements/${id}/withdraw`, { edit_revision: 1, reason: 'Too late' })
      expect(await withdraw(agreement.id)).toMatchObject({ status: 409, body: { code: 'agreement_paid' } })
      for (let i = 0; i < 4; i++) {
        const d = await s.customer(), other = (await s.sell(d.id)).body
        const [paid, withdrawn] = await Promise.allSettled([s.pay(other.order.id), withdraw(other.agreement.id)])
        const state = await s.row('SELECT payment_state,cancelled FROM orders WHERE id=$1', other.order.id)
        const won = paid.status === 'fulfilled'
        expect(state).toEqual(won ? { payment_state: 'paid', cancelled: false } : { payment_state: 'awaiting_payment', cancelled: true })
        expect(withdrawn).toMatchObject({ value: won ? { status: 409, body: { code: 'agreement_paid' } } : { status: 200 } })
        expect(await statusOf(other.agreement.id)).toBe(won ? 'issued' : 'withdrawn')
      }
    })
    it('refuses a change while another is on its way', async () => {
      const c = await s.running()
      await s.sell(c.id, { recurring_minor: 80000 })
      expect(await s.draft(c.id, { recurring_minor: 90000 })).toMatchObject({ status: 409, body: { code: 'agreement_open' } })
    })
  })

  describe('a new customer and its address', () => {
    const create = (slug: string | undefined, over: object = {}) => s.sales('POST', '/customers', { name: 'New customer', admin_name: 'Manager', admin_login: 'new@example.test', ...(slug && { slug }), request_id: randomUUID(), ...over })
    const free = () => `deal-${randomUUID().slice(0, 8)}`
    it('reserves the address with the customer, and answers the same creation again', async () => {
      const slug = free(), request_id = randomUUID(), first = await create(slug, { request_id })
      expect(first.status, JSON.stringify(first.body)).toBe(201)
      expect(await s.row('SELECT customer_id,state FROM workspace_slugs WHERE slug=$1', slug)).toEqual({ customer_id: first.body.id, state: 'active' })
      expect(await create(slug, { request_id })).toMatchObject({ status: 200, body: { id: first.body.id } })
      expect(await create(free(), { request_id })).toMatchObject({ status: 409, body: { code: 'idempotency_conflict' } })
    })
    it('refuses a taken, a reserved and a malformed address, and creates no customer', async () => {
      const slug = free(); await create(slug)
      const before = (await s.row('SELECT count(*)::int AS n FROM customers')).n
      expect(await create(slug)).toMatchObject({ status: 409, body: { code: 'workspace_slug_unavailable' } })
      expect(await create('admin')).toMatchObject({ status: 422, body: { code: 'workspace_slug_reserved' } })
      expect(await create('Not A Slug')).toMatchObject({ status: 422, body: { code: 'workspace_slug_invalid' } })
      expect((await s.row('SELECT count(*)::int AS n FROM customers')).n).toBe(before)
    })
    it('sells to a customer without a tenant only with the tenant capability', async () => {
      const made = await create(free())
      expect((await s.sell(made.body.id)).status).toBe(201)
    })
  })
})
