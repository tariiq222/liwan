import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import type { Principal } from '@liwan/commercial-contracts'
import { setup, client, money, monthly, url } from './commercial-helpers.js'
import { acceptQuote } from '../commercial/orders.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { createCustomerTerms } from '../commercial/customer-terms.js'
import { generateRenewals } from '../commercial/renewals.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { createBranchQuote, customerHttp } from '../commercial/customer-http.js'
import { listBranches } from '../commercial/branches.js'

// The agreement gives a number of places for extra branches (the included or the purchased number, the larger). The tenant fills, frees and refills them
// alone; adding, archiving and restoring never change the applied configuration, the purchased number, the terms or any price. Going over the places
// is the only refusal (403 self_change_disabled), at the quote and again when the quote is accepted.
const suite = url ? describe : describe.skip
suite('a customer fills the branch places of its agreement', () => {
  const pool = new Pool({ connectionString: url, max: 8 })
  const api = client(pool)
  const config = { installationId: 'covered-vendor', key: 'vendor-test-key-'.repeat(4), customerCommercialIssuer: 'covered-customer', customerCommercialServiceKey: 'customer-test-key-'.repeat(4) } as never
  const vendor = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage'] } as unknown as Principal
  const pricer = { actor_id: '8', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.pricing.manage', 'vendor.subscriptions.manage'] } as unknown as Principal
  let plan: { id: string }

  beforeAll(async () => {
    const { version } = await setup(pool)
    await api('POST', '/catalog/releases', { catalog_version: version, reason: 'Covered branches' })
    // Two extra branches are included; the rest are sold.
    const created = await api('POST', '/plans', { name: `Covered ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR', prices: [{ cadence: monthly, amount: money(10000) }],
      platform_limits: {}, included_bundle_revision_ids: [], optional_bundle_revision_ids: [], included_extra_branches: 2, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }],
      extra_branches_limit: 8, included_users: 1, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }], storage_prices: [{ cadence: monthly, amount: money(0) }],
      policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: 0, grace_days: 2, auto_suspend: true, auto_renew_allowed: true })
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
    await pool.query("INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,odoo_company_id) VALUES($1,$2,$3,'HQ','hq','included','active',10)", [randomUUID(), order.subscription_id, tenant])
    await pool.query("UPDATE commercial_branches SET state='active',odoo_company_id=10+substring(name from 8)::int WHERE subscription_id=$1 AND kind='extra'", [order.subscription_id])
    const principal = { actor_id: '7', kind: 'customer', customer_id: customer, tenant_id: tenant, capabilities: ['subscription.manage', 'branches.manage'] } as unknown as Principal
    return { tenant, customer, subscription: order.subscription_id as string, principal, firstQuote: quote }
  }
  const branchesOf = async (s: Scenario) => (await listBranches(pool, s.subscription)).items.filter(b => b.kind === 'extra')
  const appliedSnapshot = async (s: Scenario) => (await pool.query('SELECT r.snapshot FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id WHERE s.id=$1', [s.subscription])).rows[0].snapshot
  /** The signed customer route, as the web server calls it. */
  async function route(s: { tenant: string }, path: string, body: unknown, capabilities = ['branches.manage']) {
    const raw = JSON.stringify(body)
    const header = Buffer.from(JSON.stringify({ actor_id: '7', kind: 'customer', tenant_id: s.tenant, capabilities })).toString('base64')
    const signed = signServiceRequest({ method: 'POST', path, body: `liwan-principal:${header}\n${raw}`, actor: 7, issuer: 'covered-customer', key: 'customer-test-key-'.repeat(4) })
    return await customerHttp(pool, config, { method: 'POST', path, raw, headers: { ...signed, 'x-liwan-principal': header, 'content-type': 'application/json' } as never }) as { status: number; data: any }
  }
  const quoteFor = (s: Scenario, body: unknown) => route(s, '/v1/customer/branch-quotes', body)
  const place = (s: Scenario, quote: any) => acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }, s.principal)
  const refused = (promise: Promise<unknown>) => expect(promise).rejects.toMatchObject({ status: 403, code: 'self_change_disabled' })
  const quoteCount = async (s: Scenario) => Number((await pool.query("SELECT count(*)::int AS n FROM commercial_quotes WHERE payload->>'customer_id'=$1", [s.customer])).rows[0].n)
  /** What fulfilment does once an order is paid or needs no payment: the revision is applied and the branches it names are active or archived. */
  async function settle(s: Scenario, orderId: string, archived: string[] = []) {
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1", [orderId])
    await pool.query('UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE id=$1', [s.subscription])
    await pool.query("UPDATE commercial_branches SET state='active',archived_at=NULL,odoo_company_id=COALESCE(odoo_company_id,100000+floor(random()*800000)::int) WHERE order_id=$1 AND state='pending'", [orderId])
    if (archived.length) await pool.query("UPDATE commercial_branches SET state='archived',archived_at=now() WHERE id=ANY($1::uuid[])", [archived])
  }
  const addOne = async (s: Scenario, name: string) => { const order = (await place(s, (await quoteFor(s, { add: [{ name }] })).data)).order; await settle(s, order.id); return order }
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
    const quote = (await quoteFor(s, { add: [{ name: 'Jeddah' }] })).data
    expect(quote.due_now.minor).toBe(0)
    expect(quote.requested_extra_branches).toBe(before.extra_branch_count)
    const { order } = await place(s, quote)
    expect(order).toMatchObject({ kind: 'branch_add', payment_state: 'not_required' })
    await settle(s, order.id)
    const after = await appliedSnapshot(s)
    expect(after.extra_branch_count).toBe(before.extra_branch_count)
    expect(after.pricing).toEqual(before.pricing)
    expect((await branchesOf(s)).map(b => b.name)).toContain('Jeddah')
  })

  it('refuses an add over the places, at the quote, and stores no quote', async () => {
    const roomForOne = await scenario(1), full = await scenario(2)
    const before = [await quoteCount(roomForOne), await quoteCount(full)]
    await refused(quoteFor(roomForOne, { add: [{ name: 'One' }, { name: 'Two' }] }))
    await refused(quoteFor(full, { add: [{ name: 'One' }] }))
    expect([await quoteCount(roomForOne), await quoteCount(full)]).toEqual(before)
  })

  it('fills five sold places that had no branch, refuses the sixth, frees one and refills it, then renews at the same price', async () => {
    const s = await scenario(0)
    const sold = await sell(s, 5)
    expect(await branchesOf(s)).toHaveLength(0)
    expect((await listBranches(pool, s.subscription))).toMatchObject({ places: 5, places_used: 0 })
    for (const name of ['One', 'Two', 'Three', 'Four', 'Five']) await addOne(s, name)
    expect((await listBranches(pool, s.subscription))).toMatchObject({ places: 5, places_used: 5 })
    await refused(quoteFor(s, { add: [{ name: 'Six' }] }))
    const [first] = await branchesOf(s)
    const archive = (await quoteFor(s, { archive: [first!.id] })).data
    expect(archive.due_now.minor).toBe(0)
    const archived = (await place(s, archive)).order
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

  it('keeps the purchased number when sales adds a branch to places that were sold and hold none yet', async () => {
    const s = await scenario(0)
    await sell(s, 5)
    const quote = await createBranchQuote(pool, s.customer, JSON.stringify({ add: [{ name: 'By sales' }] }))
    expect(quote.requested_extra_branches).toBe(5)
    expect(quote.due_now.minor).toBe(0)
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }, vendor)
    expect(order.kind).toBe('branch_add')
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
    await refused(quoteFor(s, { add: [{ name: 'More' }] }))
    const [first, second] = await branchesOf(s)
    const archive = (await quoteFor(s, { archive: [first!.id] })).data
    expect(archive.due_now.minor).toBe(0)
    await settle(s, (await place(s, archive)).order.id, [first!.id])
    await settle(s, (await place(s, (await quoteFor(s, { archive: [second!.id] })).data)).order.id, [second!.id])
    // Back at the places: a restore would pass them again.
    await refused(quoteFor(s, { restore: [first!.id] }))
  })

  it('keeps the purchased number when sales archives, restores or adds, however many branches exist', async () => {
    const s = await scenario(0)
    await sell(s, 5)
    await addOne(s, 'One'); await addOne(s, 'Two')
    const [first] = await branchesOf(s)
    const archive = await createBranchQuote(pool, s.customer, JSON.stringify({ archive: [first!.id] }))
    expect(archive.requested_extra_branches).toBe(5)
    expect(archive.due_now.minor).toBe(0)
    const order = (await acceptQuote(pool, { quote_id: archive.id, expected_subscription_revision: archive.expected_subscription_revision, idempotency_key: randomUUID() }, vendor)).order
    await settle(s, order.id, [first!.id])
    expect((await appliedSnapshot(s)).extra_branch_count).toBe(5)
    const restore = await createBranchQuote(pool, s.customer, JSON.stringify({ restore: [first!.id] }))
    expect(restore.requested_extra_branches).toBe(5)
    const add = await createBranchQuote(pool, s.customer, JSON.stringify({ add: [{ name: 'Three' }] }))
    expect(add.requested_extra_branches).toBe(5)
  })

  it('frees a place by archiving any branch and refills it by restoring, with nothing to pay', async () => {
    const s = await scenario(3)
    const [first] = await branchesOf(s)
    const archive = (await quoteFor(s, { archive: [first!.id] })).data
    const order = (await place(s, archive)).order
    expect(order).toMatchObject({ kind: 'branch_archive', payment_state: 'not_required' })
    await settle(s, order.id, [first!.id])
    const restore = (await quoteFor(s, { restore: [first!.id] })).data
    expect(restore.due_now.minor).toBe(0)
    expect((await place(s, restore)).order).toMatchObject({ kind: 'branch_restore', payment_state: 'not_required' })
  })

  it('refuses a restore when every place is taken again', async () => {
    const s = await scenario(2)
    const [first] = await branchesOf(s)
    await settle(s, (await place(s, (await quoteFor(s, { archive: [first!.id] })).data)).order.id, [first!.id])
    await addOne(s, 'Took the place')
    await refused(quoteFor(s, { restore: [first!.id] }))
  })

  it('leaves a branch of another tenant out of reach', async () => {
    const mine = await scenario(2), other = await scenario(2)
    const [theirs] = await branchesOf(other)
    await expect(quoteFor(mine, { archive: [theirs!.id] })).rejects.toMatchObject({ status: 404, code: 'branch_not_found' })
    await expect(quoteFor(mine, { restore: [theirs!.id] })).rejects.toMatchObject({ status: 404, code: 'branch_not_found' })
  })

  it('refuses an add quote that went stale because sales changed the subscription after it', async () => {
    const s = await scenario(1)
    const stale = (await quoteFor(s, { add: [{ name: 'Stale' }] })).data
    const salesQuote = await createBranchQuote(pool, s.customer, JSON.stringify({ add: [{ name: 'By sales' }, { name: 'By sales 2' }] }))
    await acceptQuote(pool, { quote_id: salesQuote.id, expected_subscription_revision: salesQuote.expected_subscription_revision, idempotency_key: randomUUID() }, vendor)
    await expect(place(s, stale)).rejects.toMatchObject({ status: 409 })
  })

  it('refuses an archive quote and a restore quote that went stale before they are placed', async () => {
    const s = await scenario(2)
    const [first, second] = await branchesOf(s)
    const archive = (await quoteFor(s, { archive: [first!.id] })).data
    // Another change is placed first: the revision moves, so the quote cannot be placed.
    const other = (await place(s, (await quoteFor(s, { archive: [second!.id] })).data)).order
    await settle(s, other.id, [second!.id])
    await expect(place(s, archive)).rejects.toMatchObject({ status: 409 })
    // A restore quoted while a place is free is stale once that place is taken.
    const restore = (await quoteFor(s, { restore: [second!.id] })).data
    await addOne(s, 'Took it')
    await expect(place(s, restore)).rejects.toMatchObject({ status: 409 })
    // The same, with the revision unchanged: the places are rechecked under the lock when the order reserves its rows.
    const lastPlace = await scenario(1)
    const adds = (await quoteFor(lastPlace, { add: [{ name: 'A' }] })).data
    await pool.query("INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,odoo_company_id) VALUES($1,$2,$3,'Slipped in','extra','free_extra','active',999)", [randomUUID(), lastPlace.subscription, lastPlace.tenant])
    await refused(place(lastPlace, adds))
  })

  it('refuses at acceptance a paid branch quote that sales made, whoever asks to place it', async () => {
    const s = await scenario(1)
    const paid = await createBranchQuote(pool, s.customer, JSON.stringify({ add: [{ name: 'One' }, { name: 'Two' }] }))
    expect(paid.due_now.minor).toBeGreaterThan(0)
    await refused(place(s, paid))
    expect((await pool.query("SELECT count(*)::int AS n FROM orders WHERE subscription_id=$1 AND kind='branch_add'", [s.subscription])).rows[0].n).toBe(0)
    // The same quote placed by sales is not refused.
    expect((await acceptQuote(pool, { quote_id: paid.id, expected_subscription_revision: paid.expected_subscription_revision, idempotency_key: randomUUID() }, vendor)).order.kind).toBe('branch_add')
  })

  it('lets two concurrent adds for the last place pass only once', async () => {
    const s = await scenario(1)
    const [a, b] = await Promise.all([quoteFor(s, { add: [{ name: 'A' }] }), quoteFor(s, { add: [{ name: 'B' }] })])
    const results = await Promise.allSettled([place(s, a.data), place(s, b.data)])
    expect(results.filter(r => r.status === 'fulfilled')).toHaveLength(1)
    const lost = results.find(r => r.status === 'rejected') as PromiseRejectedResult
    expect(lost.reason).toMatchObject({ status: 409 })
    expect((await branchesOf(s)).filter(x => ['A', 'B'].includes(x.name))).toHaveLength(1)
  })

  it('still needs the branches capability, and has no route to start a trial', async () => {
    const s = await scenario(1)
    await expect(route(s, '/v1/customer/branch-quotes', { add: [{ name: 'X' }] }, ['subscription.manage'])).rejects.toMatchObject({ status: 403 })
    await expect(route(s, '/v1/customer/trial', { kind: 'new', plan_revision_id: plan.id }, ['subscription.manage'])).rejects.toMatchObject({ status: 404 })
  })

  describe('the terms of the applied configuration', () => {
    const base = (price: number) => ({ reason: 'Saved terms', base_price: { cadence: monthly, amount: money(price) } })
    const topup = (s: Scenario) => ({ kind: 'change' as const, plan_revision_id: plan.id, bundle_revision_ids: [] as string[], cadence: monthly, requested_extra_branches: 1, requested_users: 1, requested_storage_mb: 0, ai_topup_minor: 2500 })
    const topupQuote = async (s: Scenario) => {
      await pool.query("UPDATE ai_billing_settings SET topup_amounts_minor='{2500,5000}',topup_minimum_minor=2500,usd_rate=3.75")
      const revision = (await pool.query('SELECT revision FROM subscriptions WHERE id=$1', [s.subscription])).rows[0].revision
      return createQuoteForCustomer(pool, { customer_id: s.customer, topupOnly: true, pinTerms: true, request: { ...topup(s), expected_subscription_revision: revision } })
    }
    it.each([['cheaper', 5000], ['dearer', 20000]])('keeps price, renewal and terms as applied when %s terms were saved and never placed (no terms applied)', async (_name, price) => {
      const s = await scenario(1)
      await createCustomerTerms(pool, { ...base(price), customer_id: s.customer }, pricer)
      const branch = (await quoteFor(s, { add: [{ name: 'Pinned' }] })).data
      expect(branch.terms_revision_id).toBeNull()
      expect(branch.due_now.minor).toBe(0)
      expect(branch.next_renewal.minor).toBe(s.firstQuote.next_renewal.minor)
      const top = await topupQuote(s)
      expect(top.terms_revision_id).toBeNull()
      expect(top.next_renewal.minor).toBe(s.firstQuote.next_renewal.minor)
    })
    it('lets a plain top-up through on a snapshot that still holds the plan ceiling as its branch limit, and still refuses a changed count', async () => {
      const s = await scenario(1)
      // An older snapshot delivered the plan's ceiling (8) where the places (2) are delivered now: the recompiled limit differs, the count does not.
      await pool.query('ALTER TABLE subscription_revisions DISABLE TRIGGER subscription_revisions_guard')
      try {
        await pool.query(`UPDATE subscription_revisions SET snapshot=jsonb_set(snapshot,'{entitlement,features,branches.extra_limit}','8') WHERE id=(SELECT applied_revision_id FROM subscriptions WHERE id=$1)`, [s.subscription])
      } finally { await pool.query('ALTER TABLE subscription_revisions ENABLE TRIGGER subscription_revisions_guard') }
      expect((await appliedSnapshot(s)).entitlement.features['branches.extra_limit']).toBe(8)
      expect((await topupQuote(s)).lines.some(line => line.kind === 'ai_topup')).toBe(true)
      await refused(createQuoteForCustomer(pool, { customer_id: s.customer, topupOnly: true, pinTerms: true, request: { ...topup(s), requested_extra_branches: 2, expected_subscription_revision: (await pool.query('SELECT revision FROM subscriptions WHERE id=$1', [s.subscription])).rows[0].revision } }))
    })
    it('keeps the terms applied when newer ones were saved, and refuses a quote that carries other terms at acceptance', async () => {
      const s = await scenario(1, base(8000))
      const applied = (await appliedSnapshot(s)).terms_revision_id
      expect(applied).toBeTruthy()
      await createCustomerTerms(pool, { ...base(3000), customer_id: s.customer }, pricer)
      const branch = (await quoteFor(s, { add: [{ name: 'Pinned' }] })).data
      expect(branch.terms_revision_id).toBe(applied)
      expect(branch.next_renewal.minor).toBe(s.firstQuote.next_renewal.minor)
      expect((await topupQuote(s)).terms_revision_id).toBe(applied)
      // A top-up quote that names the newer terms (sales can; the customer cannot) is not the customer's to place.
      const newer = await createCustomerTerms(pool, { ...base(2000), customer_id: s.customer }, pricer)
      await pool.query("UPDATE ai_billing_settings SET topup_amounts_minor='{2500,5000}',topup_minimum_minor=2500,usd_rate=3.75")
      const revision = (await pool.query('SELECT revision FROM subscriptions WHERE id=$1', [s.subscription])).rows[0].revision
      const foreign = await createQuoteForCustomer(pool, { customer_id: s.customer, request: { ...topup(s), terms_revision_id: newer.id, expected_subscription_revision: revision } })
      expect(foreign.terms_revision_id).toBe(newer.id)
      await refused(place(s, foreign))
    })
  })
})
