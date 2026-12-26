import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { AI_UNITS_MAX } from '@liwan/commercial-contracts'
import { createRelease } from '../../commercial/catalog-releases.js'
import { grantedUnits } from '../../commercial/ai-ledger.js'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { transaction } from '../../db.js'
import { switchSource, type TenantSource } from '../../entitlements/source.js'
import { insertRelease, markApplied } from '../../entitlements/store.js'
import type { InvoicePaid } from '../../events/catalogue.js'
import { runEvaluatePass } from '../evaluate-pass.js'
import { packCreditTotal, recordPaidInvoice, resolveHeldCredits, storageCreditMb } from '../credits.js'
import type { BillingSourceContext, BillingSourceMapping } from '../mapping.js'
import { applySnapshot } from '../snapshot-store.js'
import { MAPPING, NO_PRODUCTS, snapshotOf } from './support.js'

const suite = url ? describe : describe.skip

suite('billing source: pack credits', () => {
  const pool = new Pool({ connectionString: url })
  let mapping: BillingSourceMapping = MAPPING
  const ctx = (): BillingSourceContext => ({ mapping, now: () => new Date() })
  let counter = 0
  const nextId = () => Date.now() * 10 + ++counter

  beforeAll(async () => {
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'billing-source-test', actorUid: 7 }, { catalog_version: version, reason: 'billing source credits tests' }, NO_PRODUCTS)
  })
  afterAll(async () => { await pool.end() })

  /**
   * A workspace that billing created and handed over: its customer and subscription rows exist, as in production, and its
   * source is `billing_source` (or the given one) with a delivered release, so a credited pack can be pushed.
   */
  async function workspace(source: TenantSource = 'billing_source') {
    const tenant = randomUUID(), customer = randomUUID(), slug = `t${tenant.replaceAll('-', '').slice(0, 20)}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Credits','saas','shared_managed',$2,true)", [tenant, `bs-${tenant}`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$2,$2,true,1)', [tenant, slug, `${slug}.example.test`])
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Credits customer',$2)", [customer, tenant])
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,'active')", [randomUUID(), customer, tenant])
    const applied = { id: randomUUID(), tenantId: tenant, source: 'billing' as const, revisionId: randomUUID(),
      entitlement: { modules: ['liwan_core'], features: { 'tasks.enabled': true }, digest: '1'.repeat(64), compiler_version: 1 } }
    await insertRelease(pool, applied)
    await markApplied(pool, applied.id)
    if (source !== 'billing') await transaction(pool, client => switchSource(client, { tenantId: tenant, to: source, actor: 'tester', reason: 'credits test' }))
    return { tenant, customer }
  }
  /** Stores a Liwan subscription of the customer reference and binds it to the tenant. */
  async function subscribe(customerRef: string, tenant: string | null) {
    const id = nextId()
    await transaction(pool, client => applySnapshot(client, snapshotOf({ id, revision: 1, status: 'active', customer: { id: nextId(), external_ref: customerRef } }), 'event', ctx()))
    if (tenant) await pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE subscription_id=$1', [id, tenant])
    return id
  }
  const invoice = (customerRef: string | null, lines: InvoicePaid['lines'], invoiceId = nextId()): InvoicePaid => ({ invoice_id: invoiceId, customer_external_ref: customerRef, lines })
  const record = (paid: InvoicePaid) => transaction(pool, client => recordPaidInvoice(client, paid, ctx()))
  const resolve = (customerRef: string) => transaction(pool, client => resolveHeldCredits(client, customerRef, ctx()))
  const rows = async (invoiceId: number) => (await pool.query('SELECT line_no,product_code,state,cause,kind,amount::text AS amount,control_tenant_id FROM billing_source_pack_credits WHERE invoice_id=$1 ORDER BY line_no', [invoiceId])).rows
  const aiPushes = async (tenant: string) => (await pool.query("SELECT state FROM shared_jobs WHERE control_tenant_id=$1 AND payload#>>'{authority,ai_push}'='true'", [tenant])).rows

  it('credits an AI pack once: the ledger total rises by quantity times the mapped units and one balance push is queued', async () => {
    const { tenant, customer } = await workspace()
    const ref = `CUST-${randomUUID()}`
    await subscribe(ref, tenant)
    const before = await grantedUnits(pool, customer)
    const paid = invoice(ref, [{ product_code: 'AI-CREDIT-100', quantity: 3 }, { product_code: 'APP-CRM', quantity: 1 }, { product_code: null, quantity: 1 }])
    await record(paid)
    await record(paid)
    expect(await rows(paid.invoice_id)).toEqual([{ line_no: 0, product_code: 'AI-CREDIT-100', state: 'credited', cause: null, kind: 'ai', amount: '300000', control_tenant_id: tenant }])
    expect(await grantedUnits(pool, customer)).toBe(before + 300000)
    expect(await packCreditTotal(pool, customer, 'ai')).toBe(300000n)
    expect(await aiPushes(tenant)).toEqual([{ state: 'queued' }])
    await resolve(ref)
    expect(await grantedUnits(pool, customer)).toBe(before + 300000)
    expect(await aiPushes(tenant)).toHaveLength(1)
  })

  it('holds a pack paid before its subscription is known and credits it when a bound subscription appears', async () => {
    const { tenant, customer } = await workspace()
    const ref = `CUST-${randomUUID()}`
    const paid = invoice(ref, [{ product_code: 'AI-CREDIT-100', quantity: 1 }])
    await record(paid)
    expect(await rows(paid.invoice_id)).toMatchObject([{ state: 'held', cause: 'customer_unknown', kind: 'ai' }])
    await subscribe(ref, null)
    await resolve(ref)
    expect(await rows(paid.invoice_id)).toMatchObject([{ state: 'held', cause: 'customer_unknown' }])
    await pool.query('UPDATE billing_source_subscriptions SET control_tenant_id=$2,bound_at=now() WHERE customer_ref=$1', [ref, tenant])
    const before = await grantedUnits(pool, customer)
    await resolve(ref)
    expect(await rows(paid.invoice_id)).toMatchObject([{ state: 'credited', amount: '100000' }])
    expect(await grantedUnits(pool, customer)).toBe(before + 100000)
  })

  it('holds a pack of a customer another source feeds, a customer two subscriptions share, and a workspace without a customer row', async () => {
    const manual = await workspace('manual'), ref = `CUST-${randomUUID()}`
    await subscribe(ref, manual.tenant)
    const other = invoice(ref, [{ product_code: 'AI-CREDIT-100', quantity: 1 }])
    await record(other)
    expect(await rows(other.invoice_id)).toMatchObject([{ state: 'held', cause: 'other_source' }])
    expect(await packCreditTotal(pool, manual.customer, 'ai')).toBe(0n)

    const one = await workspace(), two = await workspace(), shared = `CUST-${randomUUID()}`
    await subscribe(shared, one.tenant)
    await subscribe(shared, two.tenant)
    const ambiguous = invoice(shared, [{ product_code: 'AI-CREDIT-100', quantity: 1 }])
    await record(ambiguous)
    expect(await rows(ambiguous.invoice_id)).toMatchObject([{ state: 'held', cause: 'customer_ambiguous' }])

    const bare = randomUUID(), bareRef = `CUST-${randomUUID()}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Bare','saas','shared_managed',$2,true)", [bare, `bs-${bare}`])
    await transaction(pool, async client => {
      await client.query("SELECT set_config('liwan.entitlement_writer','billing_source',true)")
      await client.query("INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,'billing_source')", [bare])
    })
    await subscribe(bareRef, bare)
    const missing = invoice(bareRef, [{ product_code: 'AI-CREDIT-100', quantity: 1 }])
    await record(missing)
    expect(await rows(missing.invoice_id)).toMatchObject([{ state: 'held', cause: 'customer_missing' }])
  })

  it('refuses a pack over the lifetime cap and a quantity that is not a whole number, for good', async () => {
    const { tenant, customer } = await workspace()
    const ref = `CUST-${randomUUID()}`
    await subscribe(ref, tenant)
    const before = await grantedUnits(pool, customer)
    const huge = invoice(ref, [{ product_code: 'AI-CREDIT-100', quantity: Math.ceil(AI_UNITS_MAX / 100000) + 1 }])
    const fraction = invoice(ref, [{ product_code: 'AI-CREDIT-100', quantity: 1.5 }])
    await record(huge)
    await record(fraction)
    expect(await rows(huge.invoice_id)).toMatchObject([{ state: 'refused', cause: 'over_cap' }])
    expect(await rows(fraction.invoice_id)).toMatchObject([{ state: 'refused', cause: 'quantity_invalid' }])
    await resolve(ref)
    expect(await grantedUnits(pool, customer)).toBe(before)
  })

  it('keeps a line with an unknown code until the mapping names it, then credits it or drops it', async () => {
    const { tenant, customer } = await workspace()
    const ref = `CUST-${randomUUID()}`
    await subscribe(ref, tenant)
    const paid = invoice(ref, [{ product_code: 'AI-NEW', quantity: 2 }, { product_code: 'GADGET', quantity: 1 }])
    await record(paid)
    expect(await rows(paid.invoice_id)).toMatchObject([{ state: 'unmapped', cause: null, kind: null }, { state: 'unmapped' }])
    mapping = { ...MAPPING, products: { ...MAPPING.products, 'AI-NEW': { kind: 'ai_pack', units_per_unit: 1000 }, GADGET: { kind: 'ignored' } } }
    try {
      const before = await grantedUnits(pool, customer)
      await resolve(ref)
      expect(await rows(paid.invoice_id)).toMatchObject([{ product_code: 'AI-NEW', state: 'credited', amount: '2000' }])
      expect(await grantedUnits(pool, customer)).toBe(before + 2000)
    } finally { mapping = MAPPING }
  })

  it('credits a storage pack for the life of the workspace and authors a release with the added capacity', async () => {
    const { tenant } = await workspace()
    const ref = `CUST-${randomUUID()}`
    const id = await subscribe(ref, tenant)
    await transaction(pool, client => import('../evaluate.js').then(({ evaluateSubscription }) => evaluateSubscription(client, String(id), ctx())))
    const storage = async () => (await pool.query("SELECT entitlement->'features'->>'storage.limit_mb' AS mb FROM entitlement_releases WHERE control_tenant_id=$1 AND source='billing_source' AND authorized ORDER BY created_at DESC,id DESC LIMIT 1", [tenant])).rows[0]?.mb
    const before = Number(await storage())
    const paid = invoice(ref, [{ product_code: 'STORAGE-PACK-10GB', quantity: 2 }])
    await record(paid)
    expect(await rows(paid.invoice_id)).toMatchObject([{ state: 'credited', kind: 'storage', amount: '20480' }])
    expect(await storageCreditMb(pool, tenant)).toBe(20480n)
    expect(Number(await storage())).toBe(before + 20480)
  })

  const openIssue = async (kind: string, subject: string) => (await pool.query('SELECT detail FROM billing_source_issues WHERE kind=$1 AND subject=$2 AND resolved_at IS NULL', [kind, subject])).rows[0]

  it('opens an issue for an unmapped line and for a refusal, and closes each when its credit lands or the mapping names the code', async () => {
    const { tenant } = await workspace()
    const ref = `CUST-${randomUUID()}`
    await subscribe(ref, tenant)
    const unknown = invoice(ref, [{ product_code: 'AI-LATER', quantity: 1 }])
    const huge = invoice(ref, [{ product_code: 'AI-CREDIT-100', quantity: Math.ceil(AI_UNITS_MAX / 100000) + 1 }])
    const fraction = invoice(ref, [{ product_code: 'AI-CREDIT-100', quantity: 1.5 }])
    for (const paid of [unknown, huge, fraction]) await record(paid)
    const subject = (paid: InvoicePaid) => `invoice:${paid.invoice_id}:0`
    expect(await openIssue('unmapped_code', subject(unknown))).toEqual({ detail: { product_code: 'AI-LATER' } })
    expect(await openIssue('credit_refused', subject(huge))).toEqual({ detail: { cause: 'over_cap', product_code: 'AI-CREDIT-100' } })
    expect(await openIssue('credit_refused', subject(fraction))).toEqual({ detail: { cause: 'quantity_invalid', product_code: 'AI-CREDIT-100' } })
    mapping = { ...MAPPING, products: { ...MAPPING.products, 'AI-LATER': { kind: 'ai_pack', units_per_unit: 1 }, 'AI-CREDIT-100': { kind: 'ai_pack', units_per_unit: 1 } } }
    try {
      await resolve(ref)
      expect(await openIssue('unmapped_code', subject(unknown))).toBeUndefined()
      expect(await rows(huge.invoice_id)).toMatchObject([{ state: 'credited' }])
      expect(await openIssue('credit_refused', subject(huge))).toBeUndefined()
      expect(await openIssue('credit_refused', subject(fraction))).toBeDefined()
    } finally { mapping = MAPPING }
  })

  it('credits a held pack in the periodic pass once its customer has a bound subscription', async () => {
    const { tenant, customer } = await workspace()
    const ref = `CUST-${randomUUID()}`
    const paid = invoice(ref, [{ product_code: 'AI-CREDIT-100', quantity: 1 }])
    await record(paid)
    await subscribe(ref, tenant)
    expect(await rows(paid.invoice_id)).toMatchObject([{ state: 'held', cause: 'customer_unknown' }])
    const before = await grantedUnits(pool, customer)
    await runEvaluatePass(pool, { ctx: ctx(), log: vi.fn() })
    expect(await rows(paid.invoice_id)).toMatchObject([{ state: 'credited', amount: '100000' }])
    expect(await grantedUnits(pool, customer)).toBe(before + 100000)
    await runEvaluatePass(pool, { ctx: ctx(), log: vi.fn() })
    expect(await grantedUnits(pool, customer)).toBe(before + 100000)
  })
})
