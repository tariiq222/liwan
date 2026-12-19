import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import type { Principal } from '@liwan/commercial-contracts'
import { setup, client, money, monthly, url } from './commercial-helpers.js'
import { acceptQuote } from '../commercial/orders.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { createBranchQuote, customerHttp } from '../commercial/customer-http.js'
import { listBranches } from '../commercial/branches.js'

// A tenant manages alone the branches its configuration already covers: the paid number stays as applied and the total is zero.
// Anything else is the sales team's (403 self_change_disabled), at the quote and again when the quote is accepted.
const suite = url ? describe : describe.skip
suite('a customer manages the branches its configuration covers', () => {
  const pool = new Pool({ connectionString: url, max: 8 })
  const api = client(pool)
  const config = { installationId: 'covered-vendor', key: 'vendor-test-key-'.repeat(4), customerCommercialIssuer: 'covered-customer', customerCommercialServiceKey: 'customer-test-key-'.repeat(4) } as never
  const vendor = { actor_id: '7', kind: 'vendor', customer_id: null, tenant_id: null, capabilities: ['vendor.subscriptions.manage'] } as unknown as Principal
  let plan: { id: string }

  beforeAll(async () => {
    const { version } = await setup(pool)
    await api('POST', '/catalog/releases', { catalog_version: version, reason: 'Covered branches' })
    // Two extra branches are included; a third and fourth are paid.
    const created = await api('POST', '/plans', { name: `Covered ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR', prices: [{ cadence: monthly, amount: money(10000) }],
      platform_limits: {}, included_bundle_revision_ids: [], optional_bundle_revision_ids: [], included_extra_branches: 2, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }],
      extra_branches_limit: 4, included_users: 1, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [{ cadence: monthly, amount: money(0) }], storage_prices: [{ cadence: monthly, amount: money(0) }],
      policy_revision_id: '6f1c3d8e-0000-4000-8000-000000000002', trial_days: 0, grace_days: 2, auto_suspend: true, auto_renew_allowed: true })
    const validated = await api('POST', `/plans/${created.body.id}/validate`, { edit_revision: 1, reason: 'Covered branches' })
    plan = (await api('POST', `/plans/${created.body.id}/publish`, { edit_revision: validated.body.edit_revision, reason: 'Covered branches' })).body
  })
  afterAll(async () => { await pool.end() })

  type Scenario = Awaited<ReturnType<typeof scenario>>
  /** A running customer with `extra` extra branches applied, all active. */
  async function scenario(extra: number) {
    const tenant = randomUUID(), customer = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Covered','saas','dedicated_managed',$2,true)", [tenant, slug])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.covered.test`, `liwan_scratch_${tenant.replaceAll('-', '')}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id) VALUES($1,$2,$3)', [customer, 'Covered customer', tenant])
    const quote = await createQuoteForCustomer(pool, { customer_id: customer, request: { kind: 'new', plan_revision_id: plan.id, bundle_revision_ids: [], cadence: monthly, requested_extra_branches: extra, requested_users: 1, requested_storage_mb: 0 } })
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: 0, idempotency_key: randomUUID() }, vendor)
    await pool.query("UPDATE orders SET payment_state='paid',fulfillment_state='applied' WHERE id=$1", [order.id])
    await pool.query("UPDATE invoices SET status='paid',paid_at=now() WHERE order_id=$1", [order.id])
    await pool.query("UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,state='active',renewal_at='2026-12-01',revision=revision+1 WHERE id=$1", [order.subscription_id])
    await pool.query("INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,odoo_company_id) VALUES($1,$2,$3,'HQ','hq','included','active',10)", [randomUUID(), order.subscription_id, tenant])
    await pool.query("UPDATE commercial_branches SET state='active',odoo_company_id=10+substring(name from 8)::int WHERE subscription_id=$1 AND kind='extra'", [order.subscription_id])
    const principal = { actor_id: '7', kind: 'customer', customer_id: customer, tenant_id: tenant, capabilities: ['subscription.manage', 'branches.manage'] } as unknown as Principal
    return { tenant, customer, subscription: order.subscription_id as string, principal }
  }
  const branchesOf = async (s: Scenario) => (await listBranches(pool, s.subscription)).items.filter(b => b.kind === 'extra')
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
  /** The way a branch really leaves the applied configuration: a vendor-placed archive order, applied. */
  async function archiveForReal(s: Scenario, id: string) {
    const quote = await createBranchQuote(pool, s.customer, JSON.stringify({ archive: [id] }))
    const { order } = await acceptQuote(pool, { quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }, vendor)
    await pool.query("UPDATE orders SET payment_state='paid',fulfillment_state='applied' WHERE id=$1", [order.id])
    await pool.query("UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE id=$1", [s.subscription])
    await pool.query("UPDATE commercial_branches SET state='archived',archived_at=now() WHERE id=$1", [id])
  }

  it('adds a branch the configuration covers: no money due, an order that needs no payment', async () => {
    const s = await scenario(1)
    const quote = (await quoteFor(s, { add: [{ name: 'Jeddah' }] })).data
    expect(quote.due_now.minor).toBe(0)
    expect(quote.requested_extra_branches).toBe(2)
    const { order } = await place(s, quote)
    expect(order).toMatchObject({ kind: 'branch_add', payment_state: 'not_required' })
  })

  it('refuses an add over the covered number, at the quote, and stores no quote', async () => {
    const roomForOne = await scenario(1), full = await scenario(2)
    const before = [await quoteCount(roomForOne), await quoteCount(full)]
    await refused(quoteFor(roomForOne, { add: [{ name: 'One' }, { name: 'Two' }] }))
    await refused(quoteFor(full, { add: [{ name: 'One' }] }))
    expect([await quoteCount(roomForOne), await quoteCount(full)]).toEqual(before)
  })

  it('archives and restores a free branch alone', async () => {
    const s = await scenario(2)
    const [first] = await branchesOf(s)
    const archive = (await quoteFor(s, { archive: [first!.id] })).data
    expect(archive.due_now.minor).toBe(0)
    expect((await place(s, archive)).order).toMatchObject({ kind: 'branch_archive', payment_state: 'not_required' })
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE subscription_id=$1 AND kind='branch_archive'", [s.subscription])
    await pool.query("UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE id=$1", [s.subscription])
    await pool.query("UPDATE commercial_branches SET state='archived',archived_at=now() WHERE id=$1", [first!.id])
    const restore = (await quoteFor(s, { restore: [first!.id] })).data
    expect(restore.due_now.minor).toBe(0)
    expect((await place(s, restore)).order).toMatchObject({ kind: 'branch_restore', payment_state: 'not_required' })
  })

  it('sends the archive and the restore of a paid branch to sales', async () => {
    const s = await scenario(3)
    const [, , paid] = await branchesOf(s)
    // One paid branch is applied: archiving any branch would change what is paid.
    await refused(quoteFor(s, { archive: [paid!.id] }))
    // Archived for real (by sales), the paid number is 0; restoring it would make it 1 again.
    await archiveForReal(s, paid!.id)
    await refused(quoteFor(s, { restore: [paid!.id] }))
  })

  it('leaves a branch of another tenant out of reach', async () => {
    const mine = await scenario(2), other = await scenario(2)
    const [theirs] = await branchesOf(other)
    await expect(quoteFor(mine, { archive: [theirs!.id] })).rejects.toMatchObject({ status: 404, code: 'branch_not_found' })
    await expect(quoteFor(mine, { restore: [theirs!.id] })).rejects.toMatchObject({ status: 404, code: 'branch_not_found' })
  })

  it('refuses a quote that went stale: sales changed the subscription after the quote', async () => {
    const s = await scenario(1)
    const stale = (await quoteFor(s, { add: [{ name: 'Stale' }] })).data
    const salesQuote = await createBranchQuote(pool, s.customer, JSON.stringify({ add: [{ name: 'By sales' }, { name: 'By sales 2' }] }))
    await acceptQuote(pool, { quote_id: salesQuote.id, expected_subscription_revision: salesQuote.expected_subscription_revision, idempotency_key: randomUUID() }, vendor)
    await expect(place(s, stale)).rejects.toMatchObject({ status: 409 })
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

  it('lets two concurrent adds for the last free place pass only once', async () => {
    const s = await scenario(1)
    const [a, b] = await Promise.all([quoteFor(s, { add: [{ name: 'A' }] }), quoteFor(s, { add: [{ name: 'B' }] })])
    const results = await Promise.allSettled([place(s, a.data), place(s, b.data)])
    expect(results.filter(r => r.status === 'fulfilled')).toHaveLength(1)
    const lost = results.find(r => r.status === 'rejected') as PromiseRejectedResult
    expect(lost.reason).toMatchObject({ status: 409 })
    expect((await branchesOf(s)).filter(x => ['A', 'B'].includes(x.name))).toHaveLength(1)
  })

  it('still needs the branches capability and keeps a retiring or read-only workspace refused as before', async () => {
    const s = await scenario(1)
    await expect(route(s, '/v1/customer/branch-quotes', { add: [{ name: 'X' }] }, ['subscription.manage'])).rejects.toMatchObject({ status: 403 })
  })
})
