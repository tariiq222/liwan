import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { addCadence, type Principal } from '@liwan/commercial-contracts'
import { seedBranches, settleAgreement, setup, client, money, monthly, url } from './commercial-helpers.js'
import { acceptQuote } from '../commercial/quote-orders.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { createCustomerTerms } from '../commercial/customer-terms.js'
import { generateRenewals } from '../commercial/renewals.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { customerHttp } from '../commercial/customer-http.js'
import { listBranches } from '../commercial/branches.js'
import { orderBranchChange } from '../commercial/covered-orders.js'

// The agreement gives a number of places for extra branches (the included or the purchased number, the larger). The tenant fills, frees and refills them
// alone; adding, archiving and restoring never change the applied configuration, the purchased number, the terms or any price. Going over the places
// is the only refusal (403 self_change_disabled), checked again when the order reserves its rows.
const suite = url ? describe : describe.skip
suite('a customer fills the branch places of its agreement', () => {
  const pool = new Pool({ connectionString: url, max: 8 })
  const api = client(pool)
  const config = { installationId: 'covered-vendor', key: 'vendor-test-key-'.repeat(4), customerCommercialIssuer: 'covered-customer', customerCommercialServiceKey: 'customer-test-key-'.repeat(4) } as never
  const vendor = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage'] } as unknown as Principal
  const pricer = { actor_id: '8', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.pricing.manage', 'vendor.subscriptions.manage'] } as unknown as Principal
  let plan: { id: string }

  beforeAll(async () => {
    const { version } = await setup(pool, { grace_days: 2 })
    await api('POST', '/catalog/releases', { catalog_version: version, reason: 'Covered branches' })
    // Two extra branches are included; the rest are sold.
    const created = await api('POST', '/plans', { name: `Covered ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR', prices: [{ cadence: monthly, amount: money(10000) }],
      platform_limits: {}, included_bundle_revision_ids: [], optional_bundle_revision_ids: [], included_extra_branches: 2, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }],
      extra_branches_limit: 8, included_users: 1, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }], storage_prices: [{ cadence: monthly, amount: money(0) }],
      policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: 0 })
    const validated = await api('POST', `/plans/${created.body.id}/validate`, { edit_revision: 1, reason: 'Covered branches' })
    plan = (await api('POST', `/plans/${created.body.id}/publish`, { edit_revision: validated.body.edit_revision, reason: 'Covered branches' })).body
  })
  afterAll(async () => { await pool.end() })

  type Scenario = Awaited<ReturnType<typeof scenario>>
  /** A running customer with `extra` extra branches purchased and created, all active. `terms` are saved before the sale and so applied. */
  async function scenario(extra: number, terms?: Parameters<typeof createCustomerTerms>[1]) {
    const tenant = randomUUID(), customer = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Covered','saas','dedicated_managed',$2,true)", [tenant, slug])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.covered.test`, `liwan_scratch_${tenant.replaceAll('-', '')}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id) VALUES($1,$2,$3)', [customer, 'Covered customer', tenant])
    if (terms) await createCustomerTerms(pool, { ...terms, customer_id: customer }, pricer)
    const quote = await createQuoteForCustomer(pool, { customer_id: customer, request: { kind: 'new', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: extra, requested_users: 1, requested_storage_mb: 0 } })
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: 0, idempotency_key: randomUUID() }, vendor)
    await pool.query("UPDATE orders SET payment_state='paid',fulfillment_state='applied' WHERE id=$1", [order.id])
    await pool.query("UPDATE invoices SET status='paid',paid_at=now() WHERE order_id=$1", [order.id])
    await pool.query("UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,state='active',renewal_at='2026-12-01',revision=revision+1 WHERE id=$1", [order.subscription_id])
    await settleAgreement(pool, order.subscription_id)
    await pool.query("INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,odoo_company_id) VALUES($1,$2,$3,'HQ','hq','included','active',10)", [randomUUID(), order.subscription_id, tenant])
    await seedBranches(pool, order.subscription_id, { tenant, count: extra, free: 2 })
    const principal = { actor_id: '7', kind: 'customer', customer_id: customer, tenant_id: tenant, capabilities: ['subscription.manage', 'branches.manage'] } as unknown as Principal
    return { tenant, customer, subscription: order.subscription_id as string, principal, firstQuote: quote }
  }
  const branchesOf = async (s: Scenario) => (await listBranches(pool, s.subscription)).items.filter(b => b.kind === 'extra')
  const appliedSnapshot = async (s: Scenario) => (await pool.query('SELECT r.snapshot FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id WHERE s.id=$1', [s.subscription])).rows[0].snapshot
  /** The signed customer route, as the web server calls it. */
  async function route(s: { tenant: string }, path: string, body: unknown, capabilities = ['subscription.manage', 'branches.manage']) {
    const raw = JSON.stringify(body)
    const header = Buffer.from(JSON.stringify({ actor_id: '7', kind: 'customer', tenant_id: s.tenant, capabilities })).toString('base64')
    const signed = signServiceRequest({ method: 'POST', path, body: `liwan-principal:${header}\n${raw}`, actor: 7, issuer: 'covered-customer', key: 'customer-test-key-'.repeat(4) })
    return await customerHttp(pool, config, { method: 'POST', path, raw, headers: { ...signed, 'x-liwan-principal': header, 'content-type': 'application/json' } as never }) as { status: number; data: any }
  }
  const revisionOf = async (s: Scenario): Promise<number> => (await pool.query('SELECT revision FROM subscriptions WHERE id=$1', [s.subscription])).rows[0].revision
  /** The tenant's own order: one call places it, on the revision it read. `over` replaces that revision or the key. */
  const place = async (s: Scenario, body: object, over: object = {}) => (await route(s, '/v1/customer/branches', { expected_subscription_revision: await revisionOf(s), idempotency_key: randomUUID(), ...body, ...over })).data.order
  const refused = (promise: Promise<unknown>) => expect(promise).rejects.toMatchObject({ status: 403, code: 'self_change_disabled' })
  const chargeCount = async (s: Scenario) => Number((await pool.query('SELECT count(*)::int AS n FROM charges WHERE customer_id=$1', [s.customer])).rows[0].n)
  const chargeOf = async (order: { id: string }) => (await pool.query('SELECT c.payload FROM orders o JOIN charges c ON c.id=o.charge_id WHERE o.id=$1', [order.id])).rows[0].payload
  /** What fulfilment does once an order is paid or needs no payment: the revision is applied and the branches it names are active or archived. */
  async function settle(s: Scenario, orderId: string, archived: string[] = []) {
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1", [orderId])
    await pool.query('UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE id=$1', [s.subscription])
    await settleAgreement(pool, s.subscription)
    await pool.query("UPDATE commercial_branches SET state='active',archived_at=NULL,odoo_company_id=COALESCE(odoo_company_id,100000+floor(random()*800000)::int) WHERE order_id=$1 AND state='pending'", [orderId])
    if (archived.length) await pool.query("UPDATE commercial_branches SET state='archived',archived_at=now() WHERE id=ANY($1::uuid[])", [archived])
  }
  const addOne = async (s: Scenario, name: string) => { const order = await place(s, { add: [{ name }] }); await settle(s, order.id); return order }
  /** Sales sells `n` extra branches on the running subscription, and the change is applied. Nothing is created. */
  async function sell(s: Scenario, n: number) {
    const revision = (await pool.query('SELECT revision FROM subscriptions WHERE id=$1', [s.subscription])).rows[0].revision
    const quote = await createQuoteForCustomer(pool, { customer_id: s.customer, request: { kind: 'change', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: n, requested_users: 1, requested_storage_mb: 0, expected_subscription_revision: revision } })
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }, vendor)
    await pool.query("UPDATE orders SET payment_state='paid' WHERE id=$1", [order.id])
    await pool.query("UPDATE invoices SET status='paid',paid_at=now() WHERE order_id=$1", [order.id])
    await settle(s, order.id)
    return quote
  }

  it('adds a branch to a free place: no money due, the purchased number and the price stay as applied', async () => {
    const s = await scenario(1)
    const before = await appliedSnapshot(s)
    const order = await place(s, { add: [{ name: 'Jeddah' }] })
    expect(await chargeOf(order)).toMatchObject({ lines: [], total_minor: 0, recurring_total_minor: before.recurring_minor })
    expect(order).toMatchObject({ kind: 'branch_add', payment_state: 'not_required' })
    await settle(s, order.id)
    const after = await appliedSnapshot(s)
    expect(after.extra_branch_count).toBe(before.extra_branch_count)
    expect(after.pricing).toEqual(before.pricing)
    expect(after.recurring_minor).toBe(before.recurring_minor)
    expect((await pool.query('SELECT 1 FROM invoices WHERE order_id=$1', [order.id])).rowCount).toBe(0)
    expect((await branchesOf(s)).map(b => b.name)).toContain('Jeddah')
  })

  it('refuses an add over the places, and stores no charge', async () => {
    const roomForOne = await scenario(1), full = await scenario(2)
    const before = [await chargeCount(roomForOne), await chargeCount(full)]
    await refused(place(roomForOne, { add: [{ name: 'One' }, { name: 'Two' }] }))
    await refused(place(full, { add: [{ name: 'One' }] }))
    expect([await chargeCount(roomForOne), await chargeCount(full)]).toEqual(before)
  })

  it('fills five sold places that had no branch, refuses the sixth, frees one and refills it, then renews at the same price', async () => {
    const s = await scenario(0)
    const sold = await sell(s, 5)
    expect(await branchesOf(s)).toHaveLength(0)
    expect((await listBranches(pool, s.subscription))).toMatchObject({ places: 5, places_used: 0 })
    for (const name of ['One', 'Two', 'Three', 'Four', 'Five']) await addOne(s, name)
    expect((await listBranches(pool, s.subscription))).toMatchObject({ places: 5, places_used: 5 })
    await refused(place(s, { add: [{ name: 'Six' }] }))
    const [first] = await branchesOf(s)
    const archived = await place(s, { archive: [first!.id] })
    expect(archived.due_now.minor).toBe(0)
    await settle(s, archived.id, [first!.id])
    expect((await listBranches(pool, s.subscription))).toMatchObject({ places: 5, places_used: 4 })
    await addOne(s, 'Six')
    expect((await listBranches(pool, s.subscription))).toMatchObject({ places: 5, places_used: 5 })
    // Whatever was created, the purchased number and the price are the sold ones.
    const snapshot = await appliedSnapshot(s)
    expect(snapshot.extra_branch_count).toBe(5)
    const renewed = await generateRenewals(pool, { now: new Date('2026-12-01T09:00:00Z'), returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: s.subscription })
    void renewed
    const invoice = (await pool.query("SELECT i.total_minor FROM invoices i JOIN orders o ON o.id=i.order_id WHERE o.subscription_id=$1 AND o.kind='renewal'", [s.subscription])).rows[0]
    expect(Number(invoice.total_minor)).toBe(sold.next_renewal.minor)
  })

  it('delivers the places, not the plan ceiling, as the branch limit: at the sale, after a change, after a covered order and at renewal', async () => {
    const limitOf = async (s: Scenario) => (await appliedSnapshot(s)).entitlement.features['branches.extra_limit']
    const s = await scenario(1)
    // Two are included and the plan sells up to eight: the tenant gets two, never eight.
    expect(await limitOf(s)).toBe(2)
    await sell(s, 5)
    expect(await limitOf(s)).toBe(5)
    await addOne(s, 'One')
    expect(await limitOf(s)).toBe(5)
    await generateRenewals(pool, { now: new Date('2026-12-01T09:00:00Z'), returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: s.subscription })
    const renewal = (await pool.query("SELECT r.snapshot FROM orders o JOIN subscription_revisions r ON r.id=o.target_revision_id WHERE o.subscription_id=$1 AND o.kind='renewal'", [s.subscription])).rows[0]
    expect(renewal.snapshot.entitlement.features['branches.extra_limit']).toBe(5)
  })

  it('refuses sales lowering the purchased number below the live branches, naming the number to free first', async () => {
    const s = await scenario(0)
    await sell(s, 5)
    for (const name of ['One', 'Two', 'Three', 'Four', 'Five']) await addOne(s, name)
    const revision = (await pool.query('SELECT revision FROM subscriptions WHERE id=$1', [s.subscription])).rows[0].revision
    const lower = (requested: number) => createQuoteForCustomer(pool, { customer_id: s.customer, request: { kind: 'change', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: requested, requested_users: 1, requested_storage_mb: 0, expected_subscription_revision: revision } })
    await expect(lower(1)).rejects.toMatchObject({ status: 422, code: 'downgrade_below_usage', field: 'branches.extra_limit', detail: { used: '5' } })
    // Down to the included places, with five live, is the same refusal; down to exactly what is live is allowed.
    await expect(lower(2)).rejects.toMatchObject({ code: 'downgrade_below_usage', detail: { used: '5' } })
    expect((await lower(5)).requested_extra_branches).toBe(5)
  })

  it('lets a tenant that is over its places archive down, and still refuses it an add or a restore', async () => {
    const s = await scenario(2)
    for (const [i, name] of ['Slipped in', 'Slipped in too'].entries()) await pool.query("INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,odoo_company_id) VALUES($1,$2,$3,$4,'extra','paid','active',$5)", [randomUUID(), s.subscription, s.tenant, name, 990 + i])
    // Four live branches for two places: each archive is allowed even while it leaves the tenant over, and an add is not.
    await refused(place(s, { add: [{ name: 'More' }] }))
    const [first, second] = await branchesOf(s)
    const archive = await place(s, { archive: [first!.id] })
    expect(archive.due_now.minor).toBe(0)
    await settle(s, archive.id, [first!.id])
    await settle(s, (await place(s, { archive: [second!.id] })).id, [second!.id])
    // Back at the places: a restore would pass them again.
    await refused(place(s, { restore: [first!.id] }))
  })

  it('frees a place by archiving any branch and refills it by restoring, with nothing to pay', async () => {
    const s = await scenario(3)
    const [first] = await branchesOf(s)
    const order = await place(s, { archive: [first!.id] })
    expect(order).toMatchObject({ kind: 'branch_archive', payment_state: 'not_required' })
    await settle(s, order.id, [first!.id])
    expect(await place(s, { restore: [first!.id] })).toMatchObject({ kind: 'branch_restore', payment_state: 'not_required', due_now: { minor: 0 } })
  })

  it('refuses a restore when every place is taken again', async () => {
    const s = await scenario(2)
    const [first] = await branchesOf(s)
    await settle(s, (await place(s, { archive: [first!.id] })).id, [first!.id])
    await addOne(s, 'Took the place')
    await refused(place(s, { restore: [first!.id] }))
  })

  it('leaves a branch of another tenant out of reach', async () => {
    const mine = await scenario(2), other = await scenario(2)
    const [theirs] = await branchesOf(other)
    await expect(place(mine, { archive: [theirs!.id] })).rejects.toMatchObject({ status: 404, code: 'branch_not_found' })
    await expect(place(mine, { restore: [theirs!.id] })).rejects.toMatchObject({ status: 404, code: 'branch_not_found' })
  })

  it('refuses a change read before sales changed the subscription, or before another change of its own', async () => {
    const s = await scenario(2)
    const [first, second] = await branchesOf(s)
    const read = await revisionOf(s)
    await settle(s, (await place(s, { archive: [second!.id] })).id, [second!.id])
    await expect(place(s, { archive: [first!.id] }, { expected_subscription_revision: read })).rejects.toMatchObject({ status: 409, code: 'revision_conflict' })
    await expect(place(s, { restore: [second!.id] }, { expected_subscription_revision: read })).rejects.toMatchObject({ status: 409, code: 'revision_conflict' })
    const beforeSale = await revisionOf(s)
    await sell(s, 5)
    await expect(place(s, { add: [{ name: 'Stale' }] }, { expected_subscription_revision: beforeSale })).rejects.toMatchObject({ status: 409, code: 'revision_conflict' })
  })

  it('answers a repeated call with the same order, and refuses its key for another change', async () => {
    const s = await scenario(1)
    const body = { expected_subscription_revision: await revisionOf(s), idempotency_key: randomUUID(), add: [{ name: 'Once' }] }
    const placed = await route(s, '/v1/customer/branches', body)
    expect(placed).toMatchObject({ status: 201, data: { replay: false } })
    expect(await route(s, '/v1/customer/branches', body)).toMatchObject({ status: 200, data: { replay: true, order: { id: placed.data.order.id } } })
    await expect(route(s, '/v1/customer/branches', { ...body, add: [{ name: 'Twice' }] })).rejects.toMatchObject({ status: 409, code: 'idempotency_conflict' })
    // While the first waits for its delivery, another change waits too.
    await expect(place(s, { archive: [(await branchesOf(s))[0]!.id] })).rejects.toMatchObject({ status: 409, code: 'subscription_change_pending' })
    expect((await branchesOf(s)).filter(b => b.name === 'Once')).toHaveLength(1)
  })

  it('answers a call resent on a newer revision with the first order, even when it took the last place', async () => {
    const s = await scenario(1)
    const call = async (body: object) => { const sent = { expected_subscription_revision: await revisionOf(s), idempotency_key: randomUUID(), ...body }; return { sent, answer: await route(s, '/v1/customer/branches', sent) } }
    const resent = async ({ sent, answer }: Awaited<ReturnType<typeof call>>) => {
      const revision = await revisionOf(s)
      expect(revision).toBeGreaterThan(sent.expected_subscription_revision)
      expect(await route(s, '/v1/customer/branches', { ...sent, expected_subscription_revision: revision })).toMatchObject({ status: 200, data: { replay: true, order: { id: answer.data.order.id } } })
    }
    const added = await call({ add: [{ name: 'Last place' }] })
    await resent(added)
    await settle(s, added.answer.data.order.id)
    await resent(added)
    const [first] = await branchesOf(s)
    const archived = await call({ archive: [first!.id] })
    await resent(archived)
    await settle(s, archived.answer.data.order.id, [first!.id])
    const restored = await call({ restore: [first!.id] })
    await resent(restored)
    expect((await pool.query('SELECT count(*)::int AS n FROM orders WHERE customer_id=$1', [s.customer])).rows[0].n).toBe(4)
  })

  it('refuses a change once the paid period is over, and stores no charge', async () => {
    const s = await scenario(1), before = await chargeCount(s)
    const { period_end: end } = await appliedSnapshot(s), [first] = await branchesOf(s)
    const change = async (body: object, day: string) => orderBranchChange(pool, s.principal, { expected_subscription_revision: await revisionOf(s), idempotency_key: randomUUID(), ...body }, new Date(`${day}T09:00:00Z`))
    const after = addCadence(end, monthly, 1)
    for (const body of [{ add: [{ name: 'Late' }] }, { archive: [first!.id] }]) await expect(change(body, after)).rejects.toMatchObject({ status: 422, code: 'invalid_billing_period' })
    expect(await chargeCount(s)).toBe(before)
    expect((await change({ archive: [first!.id] }, end)).order.kind).toBe('branch_archive')
  })

  it.each([['manual_suspension=true', 'subscription_suspended'], ["state='suspended'", 'subscription_suspended'], ["state='cancelled'", 'subscription_cancelled'], ["cancel_requested_at=now(),cancel_requested_by='customer'", 'subscription_cancelling']])('answers with the state of the account (%s) before its period that is over', async (state, code) => {
    const s = await scenario(1), { period_end: end } = await appliedSnapshot(s)
    await pool.query(`UPDATE subscriptions SET ${state},revision=revision+1 WHERE id=$1`, [s.subscription])
    await expect(orderBranchChange(pool, s.principal, { expected_subscription_revision: await revisionOf(s), idempotency_key: randomUUID(), add: [{ name: 'Late' }] }, new Date(`${addCadence(end, monthly, 1)}T09:00:00Z`))).rejects.toMatchObject({ status: 409, code })
  })

  it('lets two concurrent adds for the last place pass only once', async () => {
    const s = await scenario(1)
    const results = await Promise.allSettled([place(s, { add: [{ name: 'A' }] }), place(s, { add: [{ name: 'B' }] })])
    expect(results.filter(r => r.status === 'fulfilled')).toHaveLength(1)
    const lost = results.find(r => r.status === 'rejected') as PromiseRejectedResult
    // The places are counted again under the lock, before the revision is compared.
    expect(lost.reason).toMatchObject({ status: 403, code: 'self_change_disabled' })
    expect((await branchesOf(s)).filter(x => ['A', 'B'].includes(x.name))).toHaveLength(1)
  })

  it('takes the customer from the signed session, never from the body, and has no quote or order route', async () => {
    const s = await scenario(1), other = await scenario(1)
    const body = { expected_subscription_revision: await revisionOf(s), idempotency_key: randomUUID(), add: [{ name: 'X' }] }
    for (const named of [{ customer_id: other.customer }, { tenant_id: other.tenant }]) await expect(route(s, '/v1/customer/branches', { ...body, ...named })).rejects.toMatchObject({ status: 400, code: 'forbidden_field' })
    // The server answers a body outside the contract with 422 `invalid`.
    await expect(route(s, '/v1/customer/branches', { ...body, subscription_id: other.subscription })).rejects.toMatchObject({ name: 'ZodError' })
    expect(await branchesOf(other)).toHaveLength(1)
    for (const path of ['quotes', 'orders', 'branch-quotes']) await expect(route(s, `/v1/customer/${path}`, {}, ['subscription.manage', 'branches.manage'])).rejects.toMatchObject({ status: 404 })
  })

  it.each([['branches.manage'], ['subscription.manage']])('refuses whoever holds only %s every branch change, before its body is read, and places nothing', async only => {
    const s = await scenario(2), before = await chargeCount(s), [first, second] = await branchesOf(s)
    await settle(s, (await place(s, { archive: [second!.id] })).id, [second!.id])
    for (const change of [{ add: [{ name: 'X' }] }, { archive: [first!.id] }, { restore: [second!.id] }, { unknown: true }]) {
      const body = { expected_subscription_revision: await revisionOf(s), idempotency_key: randomUUID(), ...change }
      await expect(route(s, '/v1/customer/branches', body, [only]), JSON.stringify(change)).rejects.toMatchObject({ status: 403, code: 'forbidden' })
      await expect(orderBranchChange(pool, { ...s.principal, capabilities: [only] } as Principal, body), JSON.stringify(change)).rejects.toMatchObject({ status: 403, code: 'forbidden' })
    }
    expect(await chargeCount(s)).toBe(before + 1)
    expect(await place(s, { restore: [second!.id] })).toMatchObject({ kind: 'branch_restore' })
  })

  it('has no route to start a trial', async () => {
    const s = await scenario(1)
    await expect(route(s, '/v1/customer/trial', { kind: 'new', plan_revision_id: plan.id }, ['subscription.manage'])).rejects.toMatchObject({ status: 404 })
  })

  describe('what is applied', () => {
    const base = (price: number) => ({ reason: 'Saved terms', base_price: { cadence: monthly, amount: money(price) } })
    const topup = async (s: Scenario) => (await route(s, '/v1/customer/ai-topups', { amount_minor: 2500, expected_subscription_revision: await revisionOf(s), idempotency_key: randomUUID() }, ['subscription.manage'])).data.order
    /** A branch and a top-up each renew at what is applied, and the branch keeps the terms it was sold on. */
    async function keepsApplied(s: Scenario, terms: string | null) {
      const recurring = s.firstQuote.next_renewal.minor
      expect((await chargeOf(await topup(s))).recurring_total_minor).toBe(recurring)
      await pool.query("UPDATE orders SET payment_state='paid',fulfillment_state='applied' WHERE subscription_id=$1 AND kind='ai_topup'", [s.subscription])
      const branch = await place(s, { add: [{ name: 'Pinned' }] })
      expect(await chargeOf(branch)).toMatchObject({ total_minor: 0, recurring_total_minor: recurring })
      await settle(s, branch.id)
      expect(await appliedSnapshot(s)).toMatchObject({ terms_revision_id: terms, recurring_minor: recurring })
    }
    it.each([['cheaper', 5000], ['dearer', 20000]])('keeps price, renewal and terms when %s terms were saved and never placed (no terms applied)', async (_name, price) => {
      const s = await scenario(1)
      await createCustomerTerms(pool, { ...base(price), customer_id: s.customer }, pricer)
      await keepsApplied(s, null)
    })
    it('keeps the terms applied when newer ones were saved', async () => {
      const s = await scenario(1, base(8000))
      const applied = (await appliedSnapshot(s)).terms_revision_id
      expect(applied).toBeTruthy()
      await createCustomerTerms(pool, { ...base(3000), customer_id: s.customer }, pricer)
      await keepsApplied(s, applied)
    })
    it('delivers the places over a snapshot that still holds the plan ceiling as its branch limit, and lets its top-up through', async () => {
      const s = await scenario(1)
      // An older snapshot delivered the plan's ceiling (8) where the places (2) are delivered now.
      await pool.query('ALTER TABLE subscription_revisions DISABLE TRIGGER subscription_revisions_guard')
      try {
        await pool.query(`UPDATE subscription_revisions SET snapshot=jsonb_set(snapshot,'{entitlement,features,branches.extra_limit}','8') WHERE id=(SELECT applied_revision_id FROM subscriptions WHERE id=$1)`, [s.subscription])
      } finally { await pool.query('ALTER TABLE subscription_revisions ENABLE TRIGGER subscription_revisions_guard') }
      const sold = (await appliedSnapshot(s)).entitlement
      expect(sold.features['branches.extra_limit']).toBe(8)
      const order = await topup(s)
      expect(order).toMatchObject({ kind: 'ai_topup', payment_state: 'awaiting_payment' })
      await pool.query("UPDATE orders SET payment_state='paid',fulfillment_state='applied' WHERE id=$1", [order.id])
      await addOne(s, 'One')
      const delivered = (await appliedSnapshot(s)).entitlement
      expect(delivered.features).toEqual({ ...sold.features, 'branches.extra_limit': 2 })
      // The same entitlement a sale of these places compiles.
      expect(delivered.digest).toBe(s.firstQuote.entitlement_digest)
    })
  })
})
