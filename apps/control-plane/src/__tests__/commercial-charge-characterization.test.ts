import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { sealEntitlement } from '@liwan/commercial-contracts/server'
import { client, money, monthly, publishPlan, setup, url } from './commercial-helpers.js'
import { confirmBankTransfer } from '../commercial/bank-transfer.js'
import { createQuoteForCustomer } from '../commercial/quotes.js'
import { uploadReceipt } from '../commercial/receipts.js'
import { generateRenewals } from '../commercial/renewals.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { routesB } from '../commercial/routes-b.js'
import { recordSalesTransfer, reviewTransfer } from '../commercial/transfer-review.js'
import { startTrial } from '../commercial/trial.js'
import { recordUsage } from '../commercial/usage.js'

/**
 * What every kind of order charges and delivers, pinned as a whole: the order, its invoice with each line, and the snapshot the subscription gets.
 * It goes through the routes and jobs a customer meets, so it says nothing about what stands between a quote and an invoice. The day is fixed, and
 * ahead of the database's own clock, as money cannot be dated before its invoice; only dates the code works out are compared.
 */
const START = new Date('2031-10-01T09:00:00.000Z'), CHANGE = new Date('2031-10-17T09:00:00.000Z'), RENEWAL = new Date('2031-11-01T09:00:00.000Z')
const suite = url ? describe : describe.skip

suite('what an order charges and delivers', () => {
  const pool = new Pool({ connectionString: url, max: 10 }), api = client(pool), reason = 'Charge characterization'
  const capabilities = ['vendor.read', 'vendor.tenants.manage', 'vendor.subscriptions.manage', 'vendor.billing.manage'] as any[]
  const vendor = { actor_id: 'account:901', kind: 'vendor', customer_id: null, tenant_id: null, capabilities } as any
  const names = new Map<string, string>()
  let limits: (readonly [string, string[]])[] = [], app: any, plan: any

  async function publishBundle(minor: number, from?: any) {
    const body = { name: 'Projects', description: 'Test', audience: { kind: 'public' }, catalog_release_id: app.release, selections: [{ app_id: app.id, feature_keys: ['pmo.enabled'] }], domain_limits: { 'projects.max_projects': 10 }, prices: [{ cadence: monthly, amount: money(minor) }] }
    let draft = from ? await api('POST', `/bundles/${from.id}/revisions`, { edit_revision: from.edit_revision, reason }) : await api('POST', '/bundles', body)
    if (from) draft = await api('PATCH', `/bundles/${draft.body.id}`, { ...body, edit_revision: draft.body.edit_revision, reason })
    const validated = await api('POST', `/bundles/${draft.body.id}/validate`, { edit_revision: draft.body.edit_revision, reason })
    const published = await api('POST', `/bundles/${draft.body.id}/publish`, { edit_revision: validated.body.edit_revision, reason })
    expect(published.status, JSON.stringify(published.body)).toBe(200)
    return published.body
  }
  beforeAll(async () => {
    const { version } = await setup(pool)
    const release = (await api('POST', '/catalog/releases', { catalog_version: version, reason })).body
    limits = release.applications.flatMap((a: any) => a.features.filter((f: any) => f.kind === 'limit').map((f: any) => [f.key, a.selectable ? a.features.filter((g: any) => g.kind === 'boolean').map((g: any) => g.key) : []] as const))
    app = { id: release.applications.find((a: any) => a.features.some((f: any) => f.key === 'pmo.enabled')).id, release: release.id }
    const bundle = await publishBundle(30000)
    plan = await publishPlan(api, { name: 'Pinned plan', prices: [{ cadence: monthly, amount: money(10000) }], optional_bundle_revision_ids: [bundle.id], included_extra_branches: 1, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }],
      included_users: 3, included_storage_mb: 20480, user_prices: [{ cadence: monthly, amount: money(2900) }], storage_prices: [{ cadence: monthly, amount: money(100) }], trial_days: 14 })
    names.set(plan.id, 'PLAN').set(bundle.id, 'BUNDLE').set(bundle.bundle_id, 'BUNDLE-FAMILY').set(release.id, 'RELEASE')
    app.bundle = bundle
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
  const asked = (over: Record<string, unknown> = {}) => ({ kind: 'new', plan_revision_id: plan.id, bundle_revision_ids: [app.bundle.id], cadence: monthly, requested_extra_branches: 3, requested_users: 5, requested_storage_mb: 30720, ...over })
  async function place(quote: { id: string; expected_subscription_revision: number }): Promise<string> {
    const answer = await routesB(pool, { method: 'POST', pathname: '/v1/commercial/orders', raw: JSON.stringify({ quote_id: quote.id, expected_subscription_revision: quote.expected_subscription_revision, idempotency_key: randomUUID() }), issuer: 'vendor-test', actor: 901, capabilities, stepUpFresh: true } as any, new URL('http://localhost/v1/commercial/orders'))
    expect(answer!.status).toBe(201)
    return (answer!.data as any).order.id
  }
  const ordered = async (c: Customer, request: unknown) => place(await createQuoteForCustomer(pool, { customer_id: c.id, request }))
  const invoiceOf = (order: string) => row('SELECT * FROM invoices WHERE order_id=$1', order)
  async function pay(order: string) {
    const invoice = await invoiceOf(order)
    await confirmBankTransfer(pool, { invoice_id: invoice.id, operator: 'account:902', reference: `TRF-${randomUUID().slice(0, 12)}`, amount: Number(invoice.total_minor), value_date: new Date().toISOString().slice(0, 10) })
  }
  /** What a delivery receipt leaves behind. */
  async function deliver(c: Customer) {
    const sub = await subscription(c)
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE subscription_id=$1 AND NOT cancelled AND payment_state IN ('paid','not_required')", [sub.id])
    await pool.query("UPDATE commercial_branches SET state='active' WHERE subscription_id=$1 AND state='pending'", [sub.id])
    await pool.query("UPDATE subscriptions s SET applied_revision_id=s.target_revision_id,target_revision_id=NULL,state=CASE WHEN s.state='trialing' THEN s.state ELSE 'active' END,renewal_at=(r.snapshot->>'period_end')::date,revision=s.revision+1 FROM subscription_revisions r WHERE s.id=$1 AND r.id=s.target_revision_id", [sub.id])
  }
  /** A paid and delivered first order of the plan, its application, 2 extra users, 10 GB and 2 paid branches. */
  async function running() {
    const c = await customer()
    await pay(await ordered(c, asked())); await deliver(c); await observed(c)
    return c
  }
  async function facts(order: string) {
    const o = await row('SELECT o.*,r.snapshot,r.charge_id AS revision_charge,s.state AS subscription_state,s.target_revision_id AS in_flight FROM orders o JOIN subscription_revisions r ON r.id=o.target_revision_id JOIN subscriptions s ON s.id=o.subscription_id WHERE o.id=$1', order)
    const i = await row('SELECT i.*,i.period_start::text AS starts,i.period_end::text AS ends,(i.due_at-i.created_at)::text AS after_issue FROM invoices i WHERE i.order_id=$1', order)
    // The database dates an invoice by its own clock: a due date counted from the issue is pinned as that count, and one the code worked out as the date.
    if (i) i.due = /^\d+ days?$/.test(i.after_issue) ? `${i.after_issue} after it is issued` : i.due_at
    const lines = i ? (await pool.query('SELECT l.*,l.period_start::text AS starts,l.period_end::text AS ends FROM invoice_lines l WHERE l.invoice_id=$1 ORDER BY l.position', [i.id])).rows : []
    const { entitlement, customer_id: _customer, tenant_id: _tenant, apps: _apps, limits: _limits, users, storage_mb, currency, exponent, recurring_minor, extra_branches_minor, trial_days: _trial, sold_as: _sold, ...snapshot } = o.snapshot
    // What it runs and costs stands beside what it was sold from, and says the same.
    const p = snapshot.pricing
    expect({ users, storage_mb, currency, exponent, extra_branches_minor }).toEqual({ users: entitlement.features['users.limit'], storage_mb: entitlement.features['storage.limit_mb'], currency: 'SAR', exponent: 2, extra_branches_minor: p.paid_extra_branches * p.branch_unit_minor })
    expect(recurring_minor).toBe(p.base_minor + Object.values<number>(p.bundle_minor).reduce((sum, minor) => sum + minor, 0) + extra_branches_minor + p.paid_users * p.user_unit_minor + p.paid_storage_gb * p.storage_unit_minor)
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
    expect(await facts(await ordered(c, asked()))).toMatchInlineSnapshot(`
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
        "entitlement": "92297f70af98db722127d9da6c3d84c3cc0e1b6f93d5fc08acee1c3b473d9613",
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
          "base | base | now | Pinned plan | 1 x 10000 = 10000 SAR/2 | 2031-10-01 2031-11-01 | PLAN",
          "bundle:BUNDLE | bundle | now | Projects | 1 x 30000 = 30000 SAR/2 | 2031-10-01 2031-11-01 | BUNDLE",
          "branch | branch | now | Extra branches | 2 x 5000 = 10000 SAR/2 | 2031-10-01 2031-11-01 | PLAN",
          "users | users | now | Users | 2 x 2900 = 5800 SAR/2 | 2031-10-01 2031-11-01 | PLAN",
          "storage | storage | now | Storage | 10 x 100 = 1000 SAR/2 | 2031-10-01 2031-11-01 | PLAN",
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
          "bundle_revision_ids": [
            "BUNDLE",
          ],
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 1,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "plan_revision_id": "PLAN",
          "policy_revision_id": "6f1c3d8e-0000-4000-8000-000000000002",
          "pricing": {
            "base_minor": 10000,
            "branch_unit_minor": 5000,
            "bundle_minor": {
              "BUNDLE": 30000,
            },
            "bundle_revision_ids": [
              "BUNDLE",
            ],
            "paid_extra_branches": 2,
            "paid_storage_gb": 10,
            "paid_users": 2,
            "plan_revision_id": "PLAN",
            "storage_unit_minor": 100,
            "user_unit_minor": 2900,
          },
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
          "terms_revision_id": null,
        },
      }
    `)
  })

  it('a change in the middle of the period', async () => {
    const c = await customer()
    await pay(await ordered(c, asked({ bundle_revision_ids: [], requested_extra_branches: 1, requested_users: 3, requested_storage_mb: 20480 }))); await deliver(c)
    vi.setSystemTime(CHANGE); await observed(c)
    expect(await facts(await ordered(c, asked({ kind: 'change' })))).toMatchInlineSnapshot(`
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
        "entitlement": "92297f70af98db722127d9da6c3d84c3cc0e1b6f93d5fc08acee1c3b473d9613",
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
          "bundle:BUNDLE:delta | bundle | now | Projects | 1 x 14516 = 14516 SAR/2 | 2031-10-17 2031-11-01 | BUNDLE",
          "branch:delta | branch | now | Extra branches | 2 x 4839 = 4839 SAR/2 | 2031-10-17 2031-11-01 | PLAN",
          "users:delta | users | now | Users | 2 x 1403 = 2806 SAR/2 | 2031-10-17 2031-11-01 | PLAN",
          "storage:delta | storage | now | Storage | 10 x 484 = 484 SAR/2 | 2031-10-17 2031-11-01 | PLAN",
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
          "bundle_revision_ids": [
            "BUNDLE",
          ],
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 1,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "plan_revision_id": "PLAN",
          "policy_revision_id": "6f1c3d8e-0000-4000-8000-000000000002",
          "pricing": {
            "base_minor": 10000,
            "branch_unit_minor": 5000,
            "bundle_minor": {
              "BUNDLE": 30000,
            },
            "bundle_revision_ids": [
              "BUNDLE",
            ],
            "paid_extra_branches": 2,
            "paid_storage_gb": 10,
            "paid_users": 2,
            "plan_revision_id": "PLAN",
            "storage_unit_minor": 100,
            "user_unit_minor": 2900,
          },
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
          "terms_revision_id": null,
        },
      }
    `)
  })

  it('a change that owes nothing now', async () => {
    const c = await running()
    vi.setSystemTime(CHANGE); await observed(c)
    expect(await facts(await ordered(c, asked({ kind: 'change', requested_users: 3, requested_storage_mb: 20480 })))).toMatchInlineSnapshot(`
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
          "storage_mb": 20480,
          "users": 3,
        },
        "entitlement": "e3b7d0c385f66b64989d8e029f130611395a3a97b5d9957b4e52ec02e91de998",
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
          "bundle_revision_ids": [
            "BUNDLE",
          ],
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 1,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "plan_revision_id": "PLAN",
          "policy_revision_id": "6f1c3d8e-0000-4000-8000-000000000002",
          "pricing": {
            "base_minor": 10000,
            "branch_unit_minor": 5000,
            "bundle_minor": {
              "BUNDLE": 30000,
            },
            "bundle_revision_ids": [
              "BUNDLE",
            ],
            "paid_extra_branches": 2,
            "paid_storage_gb": 0,
            "paid_users": 0,
            "plan_revision_id": "PLAN",
            "storage_unit_minor": 0,
            "user_unit_minor": 0,
          },
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
          "terms_revision_id": null,
        },
      }
    `)
  })

  it('an AI balance top-up', async () => {
    const c = await running()
    vi.setSystemTime(CHANGE); await observed(c)
    const order = await ordered(c, asked({ kind: 'change', ai_topup_minor: 2500 }))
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
        "entitlement": "92297f70af98db722127d9da6c3d84c3cc0e1b6f93d5fc08acee1c3b473d9613",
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
          "ai_topup | ai_topup | now | AI balance top-up | 1 x 2500 = 2500 SAR/2 | 2031-10-17 2031-11-01 | PLAN",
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
          "bundle_revision_ids": [
            "BUNDLE",
          ],
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 1,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "plan_revision_id": "PLAN",
          "policy_revision_id": "6f1c3d8e-0000-4000-8000-000000000002",
          "pricing": {
            "base_minor": 10000,
            "branch_unit_minor": 5000,
            "bundle_minor": {
              "BUNDLE": 30000,
            },
            "bundle_revision_ids": [
              "BUNDLE",
            ],
            "paid_extra_branches": 2,
            "paid_storage_gb": 10,
            "paid_users": 2,
            "plan_revision_id": "PLAN",
            "storage_unit_minor": 100,
            "user_unit_minor": 2900,
          },
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
          "terms_revision_id": null,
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
    const order = await ordered(c, asked({ kind: 'change', requested_extra_branches: 4 }))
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
        "entitlement": "9c81d9e338cb6c625f333c196d594446d9bacd1a4b01d399a9a7ad18d2164a05",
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
          "branch:delta | branch | now | Extra branches | 1 x 2419 = 2419 SAR/2 | 2031-10-17 2031-11-01 | PLAN",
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
          "bundle_revision_ids": [
            "BUNDLE",
          ],
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 4,
          "included_extra_branches": 1,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "plan_revision_id": "PLAN",
          "policy_revision_id": "6f1c3d8e-0000-4000-8000-000000000002",
          "pricing": {
            "base_minor": 10000,
            "branch_unit_minor": 5000,
            "bundle_minor": {
              "BUNDLE": 30000,
            },
            "bundle_revision_ids": [
              "BUNDLE",
            ],
            "paid_extra_branches": 3,
            "paid_storage_gb": 10,
            "paid_users": 2,
            "plan_revision_id": "PLAN",
            "storage_unit_minor": 100,
            "user_unit_minor": 2900,
          },
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
          "terms_revision_id": null,
        },
      }
    `)
  })

  it('a transfer finance rejected: the replacement asks for the same', async () => {
    const c = await customer(), order = await ordered(c, asked()), invoice = await invoiceOf(order)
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
        "base | base | now | Pinned plan | 1 x 10000 = 10000 SAR/2 | 2031-10-01 2031-11-01 | PLAN",
        "bundle:BUNDLE | bundle | now | Projects | 1 x 30000 = 30000 SAR/2 | 2031-10-01 2031-11-01 | BUNDLE",
        "branch | branch | now | Extra branches | 2 x 5000 = 10000 SAR/2 | 2031-10-01 2031-11-01 | PLAN",
        "users | users | now | Users | 2 x 2900 = 5800 SAR/2 | 2031-10-01 2031-11-01 | PLAN",
        "storage | storage | now | Storage | 10 x 100 = 1000 SAR/2 | 2031-10-01 2031-11-01 | PLAN",
      ]
    `)
  })

  it('a renewal after the price of an application rose', async () => {
    const c = await running()
    const raised = await publishBundle(35000, app.bundle)
    names.set(raised.id, 'RAISED')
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
        "entitlement": "92297f70af98db722127d9da6c3d84c3cc0e1b6f93d5fc08acee1c3b473d9613",
        "invoice": {
          "currency": "SAR/2",
          "due": "7 days after it is issued",
          "kind": "renewal",
          "period": "2031-11-01 2031-12-01",
          "status": "issued",
          "subtotal": 61800,
          "tax": 0,
          "total": 61800,
        },
        "lines": [
          "base | base | now | Pinned plan | 1 x 10000 = 10000 SAR/2 | 2031-11-01 2031-12-01 | PLAN",
          "bundle:BUNDLE | bundle | now | Projects | 1 x 35000 = 35000 SAR/2 | 2031-11-01 2031-12-01 | BUNDLE",
          "branch | branch | now | Extra branches | 2 x 5000 = 10000 SAR/2 | 2031-11-01 2031-12-01 | PLAN",
          "users | users | now | Users | 2 x 2900 = 5800 SAR/2 | 2031-11-01 2031-12-01 | PLAN",
          "storage | storage | now | Storage | 10 x 100 = 1000 SAR/2 | 2031-11-01 2031-12-01 | PLAN",
          "price_change:BUNDLE-FAMILY | adjustment | now | Projects: 300.00 SAR → 350.00 SAR | 1 x 0 = 0 SAR/2 | 2031-11-01 2031-12-01 | BUNDLE",
        ],
        "order": {
          "applied_before": true,
          "due": "61800 SAR/2",
          "effective_at": "2031-10-31T21:00:00.000Z",
          "fulfillment": "not_started",
          "in_flight": false,
          "kind": "renewal",
          "payment": "awaiting_payment",
          "targets_applied": true,
        },
        "snapshot": {
          "bundle_revision_ids": [
            "BUNDLE",
          ],
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 1,
          "period_end": "2031-11-01",
          "period_start": "2031-10-01",
          "plan_revision_id": "PLAN",
          "policy_revision_id": "6f1c3d8e-0000-4000-8000-000000000002",
          "pricing": {
            "base_minor": 10000,
            "branch_unit_minor": 5000,
            "bundle_minor": {
              "BUNDLE": 30000,
            },
            "bundle_revision_ids": [
              "BUNDLE",
            ],
            "paid_extra_branches": 2,
            "paid_storage_gb": 10,
            "paid_users": 2,
            "plan_revision_id": "PLAN",
            "storage_unit_minor": 100,
            "user_unit_minor": 2900,
          },
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
          "terms_revision_id": null,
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
    const notices = (await pool.query("SELECT dedupe_key,payload-'subscription_id'-'invoice_id' AS payload FROM commercial_outbox WHERE kind='billing.notice' AND payload->>'type'='price_changed'")).rows
    expect(named(JSON.parse(JSON.stringify(notices).replaceAll(sub.id, 'SUBSCRIPTION')))).toMatchInlineSnapshot(`
      [
        {
          "dedupe_key": "price_changed:SUBSCRIPTION:BUNDLE-FAMILY:RAISED",
          "payload": {
            "price_change": {
              "name": "Projects",
              "next": {
                "currency": "SAR",
                "exponent": 2,
                "minor": 35000,
              },
              "previous": {
                "currency": "SAR",
                "exponent": 2,
                "minor": 30000,
              },
            },
            "type": "price_changed",
          },
        },
      ]
    `)
  })

  it('a trial, and the first invoice it ends with', async () => {
    const c = await customer()
    await startTrial(pool, { customer_id: c.id, request: asked(), principal: vendor, now: new Date() })
    const sub = await subscription(c)
    expect(await facts((await row('SELECT id FROM orders WHERE subscription_id=$1', sub.id)).id)).toMatchInlineSnapshot(`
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
        "entitlement": "92297f70af98db722127d9da6c3d84c3cc0e1b6f93d5fc08acee1c3b473d9613",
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
          "bundle_revision_ids": [
            "BUNDLE",
          ],
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 1,
          "period_end": "2031-10-15",
          "period_start": "2031-10-01",
          "plan_revision_id": "PLAN",
          "policy_revision_id": "6f1c3d8e-0000-4000-8000-000000000002",
          "pricing": {
            "base_minor": 10000,
            "branch_unit_minor": 5000,
            "bundle_minor": {
              "BUNDLE": 30000,
            },
            "bundle_revision_ids": [
              "BUNDLE",
            ],
            "paid_extra_branches": 2,
            "paid_storage_gb": 10,
            "paid_users": 2,
            "plan_revision_id": "PLAN",
            "storage_unit_minor": 100,
            "user_unit_minor": 2900,
          },
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
          "terms_revision_id": null,
        },
      }
    `)
    await deliver(c); await observed(c)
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
        "entitlement": "92297f70af98db722127d9da6c3d84c3cc0e1b6f93d5fc08acee1c3b473d9613",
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
          "base | base | now | Pinned plan | 1 x 10000 = 10000 SAR/2 | 2031-10-15 2031-11-15 | PLAN",
          "bundle:BUNDLE | bundle | now | Projects | 1 x 30000 = 30000 SAR/2 | 2031-10-15 2031-11-15 | BUNDLE",
          "branch | branch | now | Extra branches | 2 x 5000 = 10000 SAR/2 | 2031-10-15 2031-11-15 | PLAN",
          "users | users | now | Users | 2 x 2900 = 5800 SAR/2 | 2031-10-15 2031-11-15 | PLAN",
          "storage | storage | now | Storage | 10 x 100 = 1000 SAR/2 | 2031-10-15 2031-11-15 | PLAN",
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
          "bundle_revision_ids": [
            "BUNDLE",
          ],
          "cadence": {
            "count": 1,
            "unit": "month",
          },
          "extra_branch_count": 3,
          "included_extra_branches": 1,
          "period_end": "2031-10-15",
          "period_start": "2031-10-01",
          "plan_revision_id": "PLAN",
          "policy_revision_id": "6f1c3d8e-0000-4000-8000-000000000002",
          "pricing": {
            "base_minor": 10000,
            "branch_unit_minor": 5000,
            "bundle_minor": {
              "BUNDLE": 30000,
            },
            "bundle_revision_ids": [
              "BUNDLE",
            ],
            "paid_extra_branches": 2,
            "paid_storage_gb": 10,
            "paid_users": 2,
            "plan_revision_id": "PLAN",
            "storage_unit_minor": 100,
            "user_unit_minor": 2900,
          },
          "term_end": "2032-10-01",
          "term_start": "2031-10-01",
          "terms_revision_id": null,
        },
      }
    `)
    expect((await invoiceOf(order)).due_at.toISOString()).toBe('2031-10-15T09:00:00.000Z')
  })
})
