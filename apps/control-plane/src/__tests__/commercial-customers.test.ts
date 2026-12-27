import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { subscriptionDisplayState } from '@liwan/commercial-contracts'
import { attention } from '../commercial/attention.js'
import { listClients } from '../commercial/clients.js'
import { customerView, listCustomers } from '../commercial/customers.js'
import { cancelledFirstOrderSql, latestUnresolvedOrderSql } from '../commercial/subscriptions.js'
import { migrate, transaction } from '../db.js'
import { switchSource } from '../entitlements/source.js'
import { seedTenant } from '../billing-source/__tests__/support.js'
import { seedPaymentMethod, url } from './commercial-helpers.js'
import { foundedWorkspace } from './helpers/founded-workspace.js'

function listUrl(query: Record<string, string>) {
  return new URL(`/v1/commercial/customers?${new URLSearchParams(query)}`, 'http://example.test')
}

it.each([1, 200])('returns a %d-row page using exactly one query', async size => {
  const rows = Array.from({ length: size }, (_, index) => ({
    customer: { id: `customer-${index}` }, id: `subscription-${index}`, customer_id: `customer-${index}`, tenant_id: null,
    state: 'pending', revision: 0, applied_revision_id: null, applied_row: null, target_row: null, pending_order: null,
    order_cancelled: false, renewal_at: null, auto_renew_enabled: false, auto_renew_consent_at: null, payment_method: null,
    trial_outcome: null, trial_ends_at: null, grace_ends_at: null, pending_lock: null, deletion_row: null, total: 201,
  }))
  const query = vi.fn().mockResolvedValue({ rows })
  const result = await listCustomers({ query } as unknown as Pool, listUrl({ q: 'example', limit: String(size), offset: '1' }))
  expect(query).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('LEFT JOIN subscriptions'), ['example', null, null, size, 1])
  // display_state follows the detail view's own definitions: the same latest unresolved order, and the cancelled-first-order
  // rule with its guard, so a pending subscription that already applied a revision is never read as inactive.
  const [sql] = query.mock.calls[0] as [string]
  expect(sql).toContain(`LEFT JOIN LATERAL (${latestUnresolvedOrderSql('s.id')}) o ON true`)
  expect(sql).toContain(`WHEN s.state='pending' AND ${cancelledFirstOrderSql('s')} THEN 'inactive'`)
  expect(cancelledFirstOrderSql('s')).toContain('s.applied_revision_id IS NULL')
  expect(result.items).toHaveLength(size)
  expect(result).toMatchObject({ items: rows.map(row => ({ ...row.customer, subscription: { id: row.id } })), total: 201 })
})

describe.skipIf(!url)('commercial customer page on scratch PostgreSQL', () => {
  const pool = new Pool({ connectionString: url })
  const marker = `customer-page-${randomUUID()}`
  const at = '2026-11-15T13:25:34.123Z'
  const day = '2026-11-15', renewal = '2026-12-15'
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  async function customer(name: string) {
    const id = randomUUID()
    await pool.query('INSERT INTO customers(id,name,created_at) VALUES($1,$2,$3)', [id, `${marker} ${name}`, at])
    return id
  }
  /** `unapplied`: pending with nothing applied. `appliedWhilePending`: pending although a revision was applied. */
  async function subscription(customerId: string, opts: { unapplied?: boolean; appliedWhilePending?: boolean; free?: boolean; trialOutcome?: boolean } = {}) {
    const id = randomUUID(), applied = randomUUID(), target = randomUUID()
    await pool.query(`INSERT INTO subscriptions(id,customer_id,state,renewal_at,trial_outcome) VALUES($1,$2,$3,$4,$5)`,
      [id, customerId, opts.unapplied || opts.appliedWhilePending ? 'pending' : 'active', renewal, opts.trialOutcome ? 'free_base' : null])
    const snapshot = {
      customer_id: customerId, tenant_id: randomUUID(), plan_revision_id: randomUUID(), policy_revision_id: randomUUID(),
      bundle_revision_ids: [], terms_revision_id: null, cadence: { unit: 'month', count: 1 }, term_start: day,
      term_end: '2027-11-15', period_start: day, period_end: renewal, included_extra_branches: 0, extra_branch_count: 0,
      entitlement: { catalog_release_id: randomUUID(), modules: [], features: {}, compiler_version: 'fixture', digest: 'a'.repeat(64) },
      pricing: { paid_extra_branches: 0, paid_users: 0, paid_storage_gb: 0, bundle_minor: {}, base_minor: opts.free ? 0 : 500,
        branch_unit_minor: 0, user_unit_minor: 0, storage_unit_minor: 0 },
    }
    await pool.query(`INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id,created_at)
      VALUES($1,$2,1,$3,$4,$5),($6,$2,2,$3,$7,$5)`, [applied, id, snapshot, randomUUID(), at, target, randomUUID()])
    // The revision guard accepts a changed row only with the revision raised.
    if (!opts.unapplied || opts.appliedWhilePending) await pool.query('UPDATE subscriptions SET applied_revision_id=$2,revision=revision+1 WHERE id=$1', [id, applied])
    return { id, customerId, applied, target }
  }
  async function order(sub: Awaited<ReturnType<typeof subscription>>, opts: { kind?: 'new' | 'renewal'; state?: 'paid' | 'awaiting_payment'; applied?: boolean; cancelled?: boolean } = {}) {
    const id = randomUUID()
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,quote_id,target_revision_id,payment_state,fulfillment_state,cancelled,
      effective_at,idempotency_key,request_digest,due_now_minor,currency,exponent,created_at)
      VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$1::uuid::text,'fixture',500,'SAR',2,$10)`,
    [id, sub.customerId, sub.id, opts.kind ?? 'new', randomUUID(), opts.applied ? sub.applied : sub.target, opts.state ?? 'paid',
      opts.applied ? 'applied' : 'queued', opts.cancelled ?? false, at])
    return id
  }

  it('asks for the setup of a customer billing feeds, and never of a founded or an adopted one, in all three lists', async () => {
    const own = `customer-setup-${randomUUID()}` // not the marker the other cases count
    const flagged = async (name: string) => {
      const id = randomUUID(), tenant = await seedTenant(pool, 'billing')
      await pool.query('INSERT INTO customers(id,name,tenant_id,commercial_setup_required) VALUES($1,$2,$3,true)', [id, `${own} ${name}`, tenant])
      const { id: billing } = await subscription(id)
      await pool.query('UPDATE subscriptions SET tenant_id=$2,revision=revision+1 WHERE id=$1', [billing, tenant])
      return { id, tenant }
    }
    const billed = await flagged('billed'), adopted = await flagged('adopted')
    await transaction(pool, client => switchSource(client, { tenantId: adopted.tenant, to: 'billing_source', actor: 'cli:test', reason: 'adopted by the Liwan instance' }))
    const founded = await foundedWorkspace(pool, `${own} founded`, { delivered: true })

    const listed = (await listCustomers(pool, listUrl({ q: own }))).items as { id: string; display_state: string | null }[]
    // A founded customer has no subscription here, so it has no state of one; an adopted customer keeps the state of the one it had.
    expect(Object.fromEntries(listed.map(item => [item.id, item.display_state]))).toEqual({ [billed.id]: 'setup_required', [adopted.id]: 'active', [founded.customer]: null })
    expect((await listCustomers(pool, listUrl({ q: own, state: 'setup_required' }))).items.map(item => item.id)).toEqual([billed.id])
    expect((await listClients(pool, listUrl({ q: own, state: 'setup_required' }))).items.map(item => item.customer_id)).toEqual([billed.id])
    const kinds = async (id: string) => (await attention(pool, false, id)).items.map(item => item.kind)
    expect(await kinds(billed.id)).toContain('setup_required')
    for (const id of [adopted.id, founded.customer]) expect(await kinds(id)).not.toContain('setup_required')
  })

  it('matches the per-customer view and preserves revisions, card, trial, deletion and cancellation policy', async () => {
    const absent = await customer('setup')
    const paid = await subscription(await customer('paid'))
    const card = await seedPaymentMethod(pool, paid.customerId, `synthetic-card-${paid.id}`)
    await seedPaymentMethod(pool, paid.customerId, `synthetic-card-inactive-${paid.id}`, { status: 'inactive' })
    await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by)
      VALUES($1,$2,'requested',$3,'fixture')`, [randomUUID(), paid.customerId, at])

    const pending = await subscription(await customer('pending'), { unapplied: true })
    const pendingOrder = await order(pending, { state: 'awaiting_payment' })
    await pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [pending.id, pending.target])
    const abandoned = await subscription(await customer('abandoned'), { unapplied: true })
    await order(abandoned, { state: 'awaiting_payment', cancelled: true })

    const lapsed = await subscription(await customer('lapsed'), { free: true, trialOutcome: true })
    const settled = await order(lapsed, { applied: true })
    await pool.query(`INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,trial_ended_at,state,cause,order_id)
      VALUES($1,$2,$3,$4,'done','trial_end',$5)`, [lapsed.id, lapsed.target, day, at, settled])

    const cancelled = await subscription(await customer('cancelled'))
    await pool.query(`UPDATE subscriptions SET cancel_requested_at=$2,cancel_requested_by='vendor',revision=revision+1 WHERE id=$1`, [cancelled.id, at])
    await pool.query(`INSERT INTO free_base_locks(subscription_id,pre_lock_revision_id,period_start,state,cause)
      VALUES($1,$2,$3,'pending','cancelled')`, [cancelled.id, cancelled.applied, day])

    const renewing = await subscription(await customer('renewing'))
    const renewalOrder = await order(renewing, { kind: 'renewal' })
    await pool.query(`INSERT INTO renewals(id,subscription_id,period_start,period_end,order_id,status) VALUES($1,$2,$3,$4,$5,'paid')`,
      [randomUUID(), renewing.id, day, renewal, renewalOrder])

    const result = await listCustomers(pool, listUrl({ q: `${marker} ` }))
    expect(result.total).toBe(7)
    const byId = new Map(result.items.map(item => [item.id, item]))
    // The display state of each customer, stated. A paid order that is not applied yet reads as activating, not active; a
    // cancellation that is only requested changes nothing until it takes effect.
    const displayed = new Map(result.items.map(item => [item.id, item.display_state]))
    expect(displayed).toEqual(new Map([[absent, 'setup_required'], [paid.customerId, 'active'], [pending.customerId, 'awaiting_payment'],
      [abandoned.customerId, 'inactive'], [lapsed.customerId, 'active'], [cancelled.customerId, 'active'], [renewing.customerId, 'activating']]))
    // Outside setup, the list says what the detail view's rule says for the same subscription.
    for (const [id, item] of byId) if (item.subscription) expect(displayed.get(id)).toBe(subscriptionDisplayState(item.subscription))
    expect(byId.get(absent)).toMatchObject({ display_state: 'setup_required', subscription: null })
    expect(byId.get(paid.customerId)).toMatchObject({ display_state: 'active',
      subscription: { applied: { id: paid.applied, created_at: at }, cancellable: true, auto_renew: { payment_method: { id: card } },
        deletion: { state: 'requested', requested_at: at, can_withdraw: true } } })
    expect(byId.get(paid.customerId)?.subscription?.auto_renew.payment_method).not.toHaveProperty('provider_token')
    expect(byId.get(pending.customerId)?.subscription).toMatchObject({ applied: null, target: { id: pending.target }, pending_order: { id: pendingOrder, created_at: at }, cancellable: false })
    expect(byId.get(abandoned.customerId)).toMatchObject({ display_state: 'inactive', subscription: { order_cancelled: true, pending_order: null } })
    expect(byId.get(lapsed.customerId)?.subscription).toMatchObject({ trial_reopenable: true, on_free_base: true, cancellable: false })
    expect(byId.get(cancelled.customerId)?.subscription).toMatchObject({ cancellation: { requested_at: at, requested_by: 'vendor', effective_on: renewal }, pending_free_base_lock: 'cancelled', cancellable: false })
    expect(byId.get(renewing.customerId)?.subscription).toMatchObject({ pending_order: { id: renewalOrder }, cancellable: false })
    for (const { id, ...listed } of result.items) {
      const { customer: raw } = (await pool.query('SELECT to_jsonb(c) AS customer FROM customers c WHERE id=$1', [id])).rows[0]
      const detail = await customerView(pool, { ...raw, id })
      expect(JSON.stringify(listed.subscription)).toBe(JSON.stringify(detail.subscription))
      expect(listed).not.toHaveProperty('signup_acceptance')
      expect(detail).not.toHaveProperty('signup_acceptance')
    }
    expect(await listCustomers(pool, listUrl({ q: marker, state: 'inactive', offset: '1' }))).toEqual({ items: [], total: 1 })
  })

  it('states the display_state of a pending subscription whose order was cancelled', async () => {
    const abandoned = await subscription(await customer('order cancelled before applying'), { unapplied: true })
    await order(abandoned, { state: 'awaiting_payment', cancelled: true })
    const revived = await subscription(await customer('order cancelled after applying'), { appliedWhilePending: true })
    await order(revived, { state: 'awaiting_payment', cancelled: true })
    const query = `${marker} order cancelled`
    // A cancelled first order makes only a subscription with nothing applied inactive; one that already applied a
    // revision is activating, and the filter counts with the same rule.
    const result = await listCustomers(pool, listUrl({ q: query }))
    expect(new Map(result.items.map(item => [item.id, item.display_state]))).toEqual(new Map([[abandoned.customerId, 'inactive'], [revived.customerId, 'activating']]))
    for (const { id, display_state } of result.items) {
      const { customer: raw } = (await pool.query('SELECT to_jsonb(c) AS customer FROM customers c WHERE id=$1', [id])).rows[0]
      const detail = (await customerView(pool, { ...raw, id })).subscription
      expect(detail).not.toBeNull()
      expect(display_state).toBe(subscriptionDisplayState(detail!))
    }
    expect((await listCustomers(pool, listUrl({ q: query, state: 'inactive' }))).items.map(item => item.id)).toEqual([abandoned.customerId])
    expect((await listCustomers(pool, listUrl({ q: query, state: 'activating' }))).items.map(item => item.id)).toEqual([revived.customerId])
  })

  it('issues one SQL statement for the entire 200-row page', async () => {
    const prefix = `full-page-${randomUUID()}`
    await pool.query(`WITH inserted AS (
      INSERT INTO customers(id,name) SELECT gen_random_uuid(),$1 FROM generate_series(1,200) RETURNING id
    ) INSERT INTO subscriptions(id,customer_id) SELECT gen_random_uuid(),id FROM inserted`, [prefix])
    const query = vi.spyOn(pool, 'query')
    try {
      const result = await listCustomers(pool, listUrl({ q: prefix }))
      expect(query).toHaveBeenCalledOnce()
      expect(result.total).toBe(200)
      expect(result.items).toHaveLength(200)
    } finally { query.mockRestore() }
  })
})
