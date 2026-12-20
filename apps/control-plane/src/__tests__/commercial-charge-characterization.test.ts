import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import type { AgreementTerms } from '@liwan/commercial-contracts'
import { sealEntitlement } from '@liwan/commercial-contracts/server'
import { url } from './commercial-helpers.js'
import { dealDesk, type DealDesk } from './helpers/agreements.js'
import { confirmBankTransfer } from '../commercial/bank-transfer.js'
import { orderTopup } from '../commercial/covered-orders.js'
import { putGuidePrices } from '../commercial/guide-prices.js'
import { uploadReceipt } from '../commercial/receipts.js'
import { generateRenewals } from '../commercial/renewals.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { recordSalesTransfer, reviewTransfer } from '../commercial/transfer-review.js'
import { recordUsage } from '../commercial/usage.js'

/**
 * What every kind of order charges and delivers, pinned as a whole: the order, its invoice with each line, and the snapshot the subscription gets.
 * It goes through the functions and jobs a customer meets, so it says nothing about what stands between a deal and an invoice. The day is fixed, and
 * ahead of the database's own clock, as money cannot be dated before its invoice; only dates the code works out are compared.
 */
const START = new Date('2031-10-01T09:00:00.000Z'), CHANGE = new Date('2031-10-17T09:00:00.000Z'), RENEWAL = new Date('2031-11-01T09:00:00.000Z')
const suite = url ? describe : describe.skip

suite('what an order charges and delivers', () => {
  const pool = new Pool({ connectionString: url, max: 10 })
  const names = new Map<string, string>()
  let limits: (readonly [string, string[]])[] = [], desk: DealDesk

  /** One application, 5 users, 30 GB and 3 branch places at 568.00 a month. */
  const deal: Partial<AgreementTerms> = { apps: ['projects'], users: 5, storage_mb: 30720, extra_branches: 3, recurring_minor: 56800 }
  beforeAll(async () => {
    desk = await dealDesk(pool)
    const { applications } = await desk.row('SELECT applications FROM catalog_releases WHERE id=$1', desk.release)
    limits = applications.flatMap((a: any) => a.features.filter((f: any) => f.kind === 'limit').map((f: any) => [f.key, a.selectable ? a.features.filter((g: any) => g.kind === 'boolean').map((g: any) => g.key) : []] as const))
    names.set(desk.release, 'RELEASE')
  })
  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: START })
    await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox')
    await pool.query("UPDATE billing_settings SET transfer_activation='on_record' WHERE singleton")
  })
  afterAll(async () => { vi.useRealTimers(); await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox'); await pool.end() })

  const named = (value: unknown) => JSON.parse([...names].reduce((text, [id, name]) => text.replaceAll(id, name), JSON.stringify(value)))
  const row = async (sql: string, id: string) => (await pool.query(sql, [id])).rows[0]
  async function customer() {
    const id = randomUUID(), tenant = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Pinned','saas','shared_managed',$2,true)", [tenant, slug])
    await pool.query("INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,'Pinned',$2,'Manager',$3)", [id, tenant, `${id}@example.test`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.test`, `liwan_scratch_${slug.slice(1)}`])
    return { id, tenant }
  }
  type Customer = Awaited<ReturnType<typeof customer>>
  const observed = (c: Customer) => recordUsage(pool, { tenant_id: c.tenant, observed_at: new Date(), metrics: Object.fromEntries(limits.map(([key]) => [key, 0])), limit_gates: Object.fromEntries(limits), source: 'pinned' })
  const subscription = (c: Customer) => row('SELECT * FROM subscriptions WHERE customer_id=$1', c.id)
  const ordered = async (c: Customer, over: Partial<AgreementTerms> = {}): Promise<string> => (await desk.sell(c.id, { ...deal, ...over })).order.id
  const invoiceOf = (order: string) => row('SELECT * FROM invoices WHERE order_id=$1', order)
  async function pay(order: string) {
    const invoice = await invoiceOf(order)
    await confirmBankTransfer(pool, { invoice_id: invoice.id, operator: 'account:902', reference: `TRF-${randomUUID().slice(0, 12)}`, amount: Number(invoice.total_minor), value_date: new Date().toISOString().slice(0, 10) })
  }
  /** A paid and delivered first order of the deal. */
  async function running() {
    const c = await customer(), order = await ordered(c)
    await pay(order); await desk.settle(order); await observed(c)
    return c
  }
  async function facts(order: string) {
    const o = await row('SELECT o.*,r.snapshot,r.charge_id AS revision_charge,s.state AS subscription_state,s.target_revision_id AS in_flight FROM orders o JOIN subscription_revisions r ON r.id=o.target_revision_id JOIN subscriptions s ON s.id=o.subscription_id WHERE o.id=$1', order)
    const agreement = await row('SELECT a.* FROM agreements a JOIN subscription_revisions r ON r.agreement_id=a.id WHERE r.id=$1', o.target_revision_id)
    names.set(agreement.id, 'AGREEMENT').set(o.target_revision_id, 'REVISION')
    const i = await row('SELECT i.*,i.period_start::text AS starts,i.period_end::text AS ends,(i.due_at-i.created_at)::text AS after_issue FROM invoices i WHERE i.order_id=$1', order)
    // The database dates an invoice by its own clock: a due date counted from the issue is pinned as that count, and one the code worked out as the date.
    if (i) i.due = /^\d+ days?$/.test(i.after_issue) ? `${i.after_issue} after it is issued` : i.due_at
    const lines = i ? (await pool.query('SELECT l.*,l.period_start::text AS starts,l.period_end::text AS ends FROM invoice_lines l WHERE l.invoice_id=$1 ORDER BY l.position', [i.id])).rows : []
    const { entitlement, customer_id: _customer, tenant_id: _tenant, apps: _apps, limits: _limits, users, storage_mb, currency, exponent, recurring_minor, extra_branches_minor, trial_days: _trial, sold_as: _sold, ...snapshot } = o.snapshot
    // What it runs and costs is what was agreed, and what the workspace is granted.
    expect({ users, storage_mb, currency, exponent, extra_branches_minor }).toEqual({ users: entitlement.features['users.limit'], storage_mb: entitlement.features['storage.limit_mb'], currency: 'SAR', exponent: 2, extra_branches_minor: 0 })
    expect([users, storage_mb, String(recurring_minor), snapshot.extra_branch_count]).toEqual([agreement.users, agreement.storage_mb, agreement.recurring_minor, agreement.extra_branches])
    expect(entitlement.digest).toBe(sealEntitlement(entitlement).digest)
    if (o.kind !== 'renewal' && o.target_revision_id !== o.expected_applied_revision_id) expect(o.revision_charge).toBe(o.charge_id)
    return named({
      order: { kind: o.kind, payment: o.payment_state, fulfillment: o.fulfillment_state, effective_at: o.effective_at, due: `${o.due_now_minor} ${o.currency}/${o.exponent}`, applied_before: Boolean(o.expected_applied_revision_id), targets_applied: o.target_revision_id === o.expected_applied_revision_id, in_flight: o.in_flight === o.target_revision_id },
      invoice: i ? { kind: i.kind, status: i.status, subtotal: Number(i.subtotal_minor), tax: Number(i.tax_minor), total: Number(i.total_minor), period: `${i.starts} ${i.ends}`, due: i.due, currency: `${i.currency}/${i.exponent}` } : null,
      lines: lines.map(l => [l.key, l.kind, l.timing, l.description, `${l.quantity} x ${l.unit_minor} = ${l.amount_minor} ${l.currency}/${l.exponent}`, `${l.starts} ${l.ends}`, l.source_revision_id].join(' | ')),
      // The release id is new in every run, so the pinned digest is the one the same entitlement has under a fixed id.
      entitlement: sealEntitlement({ ...entitlement, catalog_release_id: '00000000-0000-4000-8000-00000000000a' }).digest,
      capacity: { users: entitlement.features['users.limit'], storage_mb: entitlement.features['storage.limit_mb'], branches: entitlement.features['branches.extra_limit'], modules: entitlement.modules },
      snapshot,
    })
  }

  it('a first order', async () => {
    const c = await customer()
    expect(await facts(await ordered(c))).toMatchInlineSnapshot(`
      {
        "capacity": {
          "branches": 3,
          "modules": [
            "liwan_api",
            "liwan_appointments",
            "liwan_core",
            "liwan_crm",
            "liwan_documents",
            "liwan_finance",
            "liwan_hr",
            "liwan_inbox",
            "liwan_integrations_sa",
            "liwan_operations",
            "liwan_payments",
            "liwan_platform",
            "liwan_pmo",
            "liwan_purchase",
          ],
          "storage_mb": 30720,
          "users": 5,
        },
        "entitlement": "e485bc1e513d88fb61d364cfba72eb1cea16dff70e4b1edda99976a180d4cceb",
        "invoice": {
          "currency": "SAR/2",
          "due": "7 days after it is issued",
          "kind": "initial",
          "period": "2031-10-01 2031-11-01",
          "status": "issued",
          "subtotal": 56800,
          "tax": 0,
          "total": 56800,
        },
        "lines": [
          "base | base | now | Subscription | 1 x 56800 = 56800 SAR/2 | 2031-10-01 2031-11-01 | AGREEMENT",
        ],
        "order": {
          "applied_before": false,
          "due": "56800 SAR/2",
          "effective_at": "2031-09-30T21:00:00.000Z",
          "fulfillment": "not_started",
          "in_flight": true,
          "kind": "new",
          "payment": "awaiting_payment",
          "targets_applied": false,
        },
        "snapshot": {
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 0,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
        },
      }
    `)
  })

  it('a change in the middle of the period', async () => {
    const c = await customer()
    const first = await ordered(c, { users: 3, storage_mb: 20480, extra_branches: 1, recurring_minor: 10000 })
    await pay(first); await desk.settle(first)
    vi.setSystemTime(CHANGE); await observed(c)
    expect(await facts(await ordered(c))).toMatchInlineSnapshot(`
      {
        "capacity": {
          "branches": 3,
          "modules": [
            "liwan_api",
            "liwan_appointments",
            "liwan_core",
            "liwan_crm",
            "liwan_documents",
            "liwan_finance",
            "liwan_hr",
            "liwan_inbox",
            "liwan_integrations_sa",
            "liwan_operations",
            "liwan_payments",
            "liwan_platform",
            "liwan_pmo",
            "liwan_purchase",
          ],
          "storage_mb": 30720,
          "users": 5,
        },
        "entitlement": "e485bc1e513d88fb61d364cfba72eb1cea16dff70e4b1edda99976a180d4cceb",
        "invoice": {
          "currency": "SAR/2",
          "due": "7 days after it is issued",
          "kind": "change",
          "period": "2031-10-17 2031-11-01",
          "status": "issued",
          "subtotal": 22645,
          "tax": 0,
          "total": 22645,
        },
        "lines": [
          "base | base | now | Subscription | 1 x 22645 = 22645 SAR/2 | 2031-10-17 2031-11-01 | AGREEMENT",
        ],
        "order": {
          "applied_before": true,
          "due": "22645 SAR/2",
          "effective_at": "2031-10-16T21:00:00.000Z",
          "fulfillment": "not_started",
          "in_flight": true,
          "kind": "change",
          "payment": "awaiting_payment",
          "targets_applied": false,
        },
        "snapshot": {
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 0,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "term_end": "2032-10-17",
          "term_start": "2031-10-17",
        },
      }
    `)
  })

  it('a change that owes nothing now', async () => {
    const c = await running()
    vi.setSystemTime(CHANGE); await observed(c)
    expect(await facts(await ordered(c, { users: 6 }))).toMatchInlineSnapshot(`
      {
        "capacity": {
          "branches": 3,
          "modules": [
            "liwan_api",
            "liwan_appointments",
            "liwan_core",
            "liwan_crm",
            "liwan_documents",
            "liwan_finance",
            "liwan_hr",
            "liwan_inbox",
            "liwan_integrations_sa",
            "liwan_operations",
            "liwan_payments",
            "liwan_platform",
            "liwan_pmo",
            "liwan_purchase",
          ],
          "storage_mb": 30720,
          "users": 6,
        },
        "entitlement": "57378d9360e8fa9f4a42eacf775544b20950d3f6fa1d4bdc2f5e542612b34770",
        "invoice": null,
        "lines": [],
        "order": {
          "applied_before": true,
          "due": "0 SAR/2",
          "effective_at": "2031-10-16T21:00:00.000Z",
          "fulfillment": "queued",
          "in_flight": true,
          "kind": "change",
          "payment": "not_required",
          "targets_applied": false,
        },
        "snapshot": {
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 0,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "term_end": "2032-10-17",
          "term_start": "2031-10-17",
        },
      }
    `)
  })

  it('an AI balance top-up', async () => {
    const c = await running()
    vi.setSystemTime(CHANGE); await observed(c)
    const customer = { actor_id: 'customer:1', kind: 'customer', customer_id: c.id, tenant_id: c.tenant, capabilities: ['subscription.manage'] } as any
    const order = (await orderTopup(pool, customer, { amount_minor: 2500, expected_subscription_revision: (await subscription(c)).revision, idempotency_key: randomUUID() })).order.id
    expect(await facts(order)).toMatchInlineSnapshot(`
      {
        "capacity": {
          "branches": 3,
          "modules": [
            "liwan_api",
            "liwan_appointments",
            "liwan_core",
            "liwan_crm",
            "liwan_documents",
            "liwan_finance",
            "liwan_hr",
            "liwan_inbox",
            "liwan_integrations_sa",
            "liwan_operations",
            "liwan_payments",
            "liwan_platform",
            "liwan_pmo",
            "liwan_purchase",
          ],
          "storage_mb": 30720,
          "users": 5,
        },
        "entitlement": "e485bc1e513d88fb61d364cfba72eb1cea16dff70e4b1edda99976a180d4cceb",
        "invoice": {
          "currency": "SAR/2",
          "due": "7 days after it is issued",
          "kind": "change",
          "period": "2031-10-17 2031-11-01",
          "status": "issued",
          "subtotal": 2500,
          "tax": 0,
          "total": 2500,
        },
        "lines": [
          "ai_topup | ai_topup | now | AI balance top-up | 1 x 2500 = 2500 SAR/2 | 2031-10-17 2031-11-01 | REVISION",
        ],
        "order": {
          "applied_before": true,
          "due": "2500 SAR/2",
          "effective_at": "2031-10-16T21:00:00.000Z",
          "fulfillment": "not_started",
          "in_flight": false,
          "kind": "ai_topup",
          "payment": "awaiting_payment",
          "targets_applied": true,
        },
        "snapshot": {
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 0,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
        },
      }
    `)
    await pay(order)
    expect((await pool.query('SELECT amount_minor::int,currency,usd_rate::text,units::int FROM ai_topups WHERE order_id=$1', [order])).rows).toMatchInlineSnapshot(`
      [
        {
          "amount_minor": 2500,
          "currency": "SAR",
          "units": 666666,
          "usd_rate": "3.750000",
        },
      ]
    `)
  })

  it('a branch place added by the vendor', async () => {
    const c = await running()
    vi.setSystemTime(CHANGE); await observed(c)
    const order = await ordered(c, { extra_branches: 4, recurring_minor: 61800 })
    expect(await facts(order)).toMatchInlineSnapshot(`
      {
        "capacity": {
          "branches": 4,
          "modules": [
            "liwan_api",
            "liwan_appointments",
            "liwan_core",
            "liwan_crm",
            "liwan_documents",
            "liwan_finance",
            "liwan_hr",
            "liwan_inbox",
            "liwan_integrations_sa",
            "liwan_operations",
            "liwan_payments",
            "liwan_platform",
            "liwan_pmo",
            "liwan_purchase",
          ],
          "storage_mb": 30720,
          "users": 5,
        },
        "entitlement": "e4f7d9db5939572eee46b4ba5857e8a80d7adefcc54306fef7fc29d47f59423b",
        "invoice": {
          "currency": "SAR/2",
          "due": "7 days after it is issued",
          "kind": "change",
          "period": "2031-10-17 2031-11-01",
          "status": "issued",
          "subtotal": 2419,
          "tax": 0,
          "total": 2419,
        },
        "lines": [
          "base | base | now | Subscription | 1 x 2419 = 2419 SAR/2 | 2031-10-17 2031-11-01 | AGREEMENT",
        ],
        "order": {
          "applied_before": true,
          "due": "2419 SAR/2",
          "effective_at": "2031-10-16T21:00:00.000Z",
          "fulfillment": "not_started",
          "in_flight": true,
          "kind": "change",
          "payment": "awaiting_payment",
          "targets_applied": false,
        },
        "snapshot": {
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 4,
          "included_extra_branches": 0,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "term_end": "2032-10-17",
          "term_start": "2031-10-17",
        },
      }
    `)
  })

  it('a transfer finance rejected: the replacement asks for the same', async () => {
    const c = await customer(), order = await ordered(c), invoice = await invoiceOf(order)
    const { receipt } = await uploadReceipt(pool, { invoice_id: invoice.id, content: Buffer.from(`%PDF-1.7\n${randomUUID()}`), media_type: 'application/pdf', actor: 'account:901' })
    await recordSalesTransfer(pool, { invoice_id: invoice.id, actor: 'account:901', body: { receipt_id: receipt.id, reference: `TRF-${randomUUID().slice(0, 12)}`, amount: Number(invoice.total_minor), value_date: '2031-10-01' } })
    const original = await facts(order)
    const result = await reviewTransfer(pool, { invoice_id: invoice.id, reviewer: 'account:902', review: { decision: 'reject', reason_code: 'not_received' }, now: new Date() })
    const next = await row('SELECT order_id,due_at FROM invoices WHERE id=$1', result.replacement_invoice_id!)
    expect(next.due_at.toISOString()).toBe('2031-10-04T09:00:00.000Z')
    const replacement = await facts(next.order_id)
    expect(replacement).toMatchObject({ order: { payment: 'awaiting_payment', fulfillment: 'not_started' }, invoice: { ...original.invoice, status: 'issued', due: '2031-10-04T09:00:00.000Z' } })
    expect({ ...replacement, order: null, invoice: null }).toEqual({ ...original, order: null, invoice: null })
    expect(replacement.lines).toMatchInlineSnapshot(`
      [
        "base | base | now | Subscription | 1 x 56800 = 56800 SAR/2 | 2031-10-01 2031-11-01 | AGREEMENT",
      ]
    `)
  })

  it('a renewal at the agreed amount after the guide price of its application rose', async () => {
    const c = await running()
    await putGuidePrices(pool, { items: [{ item: 'app:projects', unit: 'month', guide_minor: 90000, floor_minor: 90000, included: 0, currency: 'SAR', exponent: 2 }], reason: 'Charge characterization' }, 'account:901')
    vi.setSystemTime(RENEWAL); await observed(c)
    await generateRenewals(pool, { now: new Date(), returnOrigin: fixedReturnOrigin('https://liwan.test') })
    const sub = await subscription(c), order = (await row("SELECT id FROM orders WHERE subscription_id=$1 AND kind='renewal'", sub.id)).id
    expect(await facts(order)).toMatchInlineSnapshot(`
      {
        "capacity": {
          "branches": 3,
          "modules": [
            "liwan_api",
            "liwan_appointments",
            "liwan_core",
            "liwan_crm",
            "liwan_documents",
            "liwan_finance",
            "liwan_hr",
            "liwan_inbox",
            "liwan_integrations_sa",
            "liwan_operations",
            "liwan_payments",
            "liwan_platform",
            "liwan_pmo",
            "liwan_purchase",
          ],
          "storage_mb": 30720,
          "users": 5,
        },
        "entitlement": "e485bc1e513d88fb61d364cfba72eb1cea16dff70e4b1edda99976a180d4cceb",
        "invoice": {
          "currency": "SAR/2",
          "due": "7 days after it is issued",
          "kind": "renewal",
          "period": "2031-11-01 2031-12-01",
          "status": "issued",
          "subtotal": 56800,
          "tax": 0,
          "total": 56800,
        },
        "lines": [
          "base | base | now | Subscription | 1 x 56800 = 56800 SAR/2 | 2031-11-01 2031-12-01 | AGREEMENT",
        ],
        "order": {
          "applied_before": true,
          "due": "56800 SAR/2",
          "effective_at": "2031-10-31T21:00:00.000Z",
          "fulfillment": "not_started",
          "in_flight": false,
          "kind": "renewal",
          "payment": "awaiting_payment",
          "targets_applied": true,
        },
        "snapshot": {
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 0,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
        },
      }
    `)
    expect((await pool.query('SELECT period_start::text,period_end::text,kind,status FROM renewals WHERE order_id=$1', [order])).rows).toMatchInlineSnapshot(`
      [
        {
          "kind": "renewal",
          "period_end": "2031-12-01",
          "period_start": "2031-11-01",
          "status": "invoiced",
        },
      ]
    `)
  })

  it('a trial, and the first invoice it ends with', async () => {
    const c = await customer()
    const started = await ordered(c, { trial_days: 14 }), sub = await subscription(c)
    expect(await facts(started)).toMatchInlineSnapshot(`
      {
        "capacity": {
          "branches": 3,
          "modules": [
            "liwan_api",
            "liwan_appointments",
            "liwan_core",
            "liwan_crm",
            "liwan_documents",
            "liwan_finance",
            "liwan_hr",
            "liwan_inbox",
            "liwan_integrations_sa",
            "liwan_operations",
            "liwan_payments",
            "liwan_platform",
            "liwan_pmo",
            "liwan_purchase",
          ],
          "storage_mb": 30720,
          "users": 5,
        },
        "entitlement": "e485bc1e513d88fb61d364cfba72eb1cea16dff70e4b1edda99976a180d4cceb",
        "invoice": null,
        "lines": [],
        "order": {
          "applied_before": false,
          "due": "0 SAR/2",
          "effective_at": "2031-09-30T21:00:00.000Z",
          "fulfillment": "queued",
          "in_flight": true,
          "kind": "new",
          "payment": "not_required",
          "targets_applied": false,
        },
        "snapshot": {
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 0,
          "period_end": "2031-10-15",
          "period_start": "2031-10-01",
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
        },
      }
    `)
    await desk.settle(started); await observed(c)
    vi.setSystemTime(new Date('2031-10-08T10:00:00.000Z'))
    await generateRenewals(pool, { now: new Date(), returnOrigin: fixedReturnOrigin('https://liwan.test') })
    const order = (await row("SELECT id FROM orders WHERE subscription_id=$1 AND kind='renewal'", sub.id)).id
    expect(await facts(order)).toMatchInlineSnapshot(`
      {
        "capacity": {
          "branches": 3,
          "modules": [
            "liwan_api",
            "liwan_appointments",
            "liwan_core",
            "liwan_crm",
            "liwan_documents",
            "liwan_finance",
            "liwan_hr",
            "liwan_inbox",
            "liwan_integrations_sa",
            "liwan_operations",
            "liwan_payments",
            "liwan_platform",
            "liwan_pmo",
            "liwan_purchase",
          ],
          "storage_mb": 30720,
          "users": 5,
        },
        "entitlement": "e485bc1e513d88fb61d364cfba72eb1cea16dff70e4b1edda99976a180d4cceb",
        "invoice": {
          "currency": "SAR/2",
          "due": "2031-10-15T09:00:00.000Z",
          "kind": "renewal",
          "period": "2031-10-15 2031-11-15",
          "status": "issued",
          "subtotal": 56800,
          "tax": 0,
          "total": 56800,
        },
        "lines": [
          "base | base | now | Subscription | 1 x 56800 = 56800 SAR/2 | 2031-10-15 2031-11-15 | AGREEMENT",
        ],
        "order": {
          "applied_before": true,
          "due": "56800 SAR/2",
          "effective_at": "2031-10-14T21:00:00.000Z",
          "fulfillment": "not_started",
          "in_flight": false,
          "kind": "renewal",
          "payment": "awaiting_payment",
          "targets_applied": true,
        },
        "snapshot": {
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 0,
          "period_end": "2031-10-15",
          "period_start": "2031-10-01",
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
        },
      }
    `)
    expect((await invoiceOf(order)).due_at.toISOString()).toBe('2031-10-15T09:00:00.000Z')
  })
})
