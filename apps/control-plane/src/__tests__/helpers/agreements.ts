import { randomUUID } from 'node:crypto'
import { vi } from 'vitest'
import { createApp } from '../../http.js'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { riyadhDate, type AgreementTerms, type GuidePrice, type VendorRole } from '@liwan/commercial-contracts'
import type { Pool } from 'pg'
import { confirmBankTransfer } from '../../commercial/bank-transfer.js'
import { applyReceipt, processFulfillmentOutbox } from '../../commercial/fulfillment.js'
import { generateRenewals } from '../../commercial/renewals.js'
import { fixedReturnOrigin } from '../../commercial/return-origin.js'
import { client, monthly, setup } from '../commercial-helpers.js'
import { TEST_KEY, vendorSession } from './vendor-session.js'

export type Answer = { status: number; body: any }
const CUSTOMER_KEY = 'customer-test-key-'.repeat(4)

/** The control plane behind its real HTTP server, with what an agreement test does over and over: sell, pay, deliver and renew. */
export async function agreementStage(pool: Pool) {
  const { version } = await setup(pool)
  const released = await client(pool)('POST', '/catalog/releases', { catalog_version: version, reason: 'Agreement tests' })
  if (released.status !== 201) throw new Error(`release fixture refused: ${JSON.stringify(released.body)}`)
  const release = released.body.id as string
  const config = { installationId: 'agreement-vendor', key: TEST_KEY, customerCommercialIssuer: 'agreement-customer', customerCommercialServiceKey: CUSTOMER_KEY, inventoryPath: '', repositoryRoot: '', python: 'python3', stateDir: '' }
  const server = createApp(pool, config as never).listen(0, '127.0.0.1')
  await new Promise<void>(resolve => server.once('listening', resolve))
  const origin = `http://127.0.0.1:${(server.address() as { port: number }).port}`
  const answerOf = async (response: Response): Promise<Answer> => ({ status: response.status, body: await response.json() })

  /** A signed-in vendor account with these roles. `raw` is sent as it stands, so a test can send a body that does not parse. */
  async function vendor(roles: readonly VendorRole[], stepUp = true) {
    const session = await vendorSession(pool, config.installationId, roles, { stepUp })
    const send = async (method: string, path: string, body?: unknown, raw = body === undefined ? '' : JSON.stringify(body)) => {
      const full = `/v1/commercial${path}`
      return answerOf(await fetch(origin + full, { method, headers: { ...session.headers(method, full, raw), 'content-type': 'application/json' }, body: raw || undefined }))
    }
    return Object.assign(send, { account: session.accountId })
  }
  /** The tenant's own signed call. */
  async function tenant(tenantId: string, path: string, capabilities = ['subscription.read']) {
    const header = Buffer.from(JSON.stringify({ actor_id: '7', kind: 'customer', tenant_id: tenantId, capabilities })).toString('base64')
    const signed = signServiceRequest({ method: 'GET', path, body: `liwan-principal:${header}\n`, actor: 7, issuer: 'agreement-customer', key: CUSTOMER_KEY })
    return answerOf(await fetch(origin + path, { headers: { ...signed, 'x-liwan-principal': header } }))
  }

  const terms = (over: Partial<AgreementTerms> = {}): AgreementTerms => ({ catalog_release_id: release, apps: ['crm'], users: 3, storage_mb: 10240, extra_branches: 0, ai_allowance_units: null, trial_days: 0, cadence: monthly,
    term_months: 12, end_date: null, recurring_minor: 50000, setup_fee_minor: 0, currency: 'SAR', exponent: 2, starts: 'now', ...over })
  /** Guide prices under which `terms()` costs 60000 a month and needs no approval from 40000. */
  const guide = (over: Partial<GuidePrice> = {}): GuidePrice[] => [['app:crm', 60000, 40000, 0], ['app:projects', 30000, 20000, 0], ['user', 3000, 2000, 3], ['storage_gb', 100, 50, 10], ['branch', 5000, 4000, 0]]
    .flatMap(([item, guide_minor, floor_minor, included]) => (['month', 'year'] as const).map(unit => ({ item, unit, guide_minor: Number(guide_minor) * (unit === 'year' ? 10 : 1), floor_minor: Number(floor_minor) * (unit === 'year' ? 10 : 1), currency: 'SAR', exponent: 2, included, ...over }) as GuidePrice))

  async function customer() {
    const id = randomUUID(), tenantId = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Agreement','saas','dedicated_managed',$2,true)", [tenantId, `agreement-${tenantId}`])
    await pool.query("INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,'Agreement customer',$2,'Manager','agreement@example.test')", [id, tenantId])
    return { id, tenant: tenantId }
  }
  const row = async (sql: string, ...params: unknown[]) => (await pool.query(sql, params)).rows[0]
  const subscription = (customerId: string) => row('SELECT *,renewal_at::text AS renews FROM subscriptions WHERE customer_id=$1', customerId)
  const invoiceOf = (orderId: string) => row('SELECT * FROM invoices WHERE order_id=$1', orderId)
  const amounts = async (orderId: string) => (await pool.query('SELECT l.kind,l.amount_minor::int AS minor FROM invoice_lines l JOIN invoices i ON i.id=l.invoice_id WHERE i.order_id=$1 ORDER BY l.position', [orderId])).rows
  async function pay(orderId: string) {
    const invoice = await invoiceOf(orderId)
    await confirmBankTransfer(pool, { invoice_id: invoice.id, operator: 'account:902', reference: `TRF-${randomUUID()}`, amount: Number(invoice.total_minor), value_date: riyadhDate(new Date()) })
  }
  /** The workspace answers that it runs what the order targets. */
  async function deliver(orderId: string) {
    const order = await row('SELECT o.target_revision_id,s.tenant_id,r.snapshot FROM orders o JOIN subscriptions s ON s.id=o.subscription_id JOIN subscription_revisions r ON r.id=o.target_revision_id WHERE o.id=$1', orderId)
    await pool.query('INSERT INTO fulfillment_effects(id,order_id,operation_id) VALUES($1,$2,$2::uuid::text) ON CONFLICT(order_id) DO NOTHING', [randomUUID(), orderId])
    await applyReceipt(pool, { order_id: orderId, receipt: { order_id: orderId, tenant_id: order.tenant_id, target_revision_id: order.target_revision_id, observed_entitlement_digest: order.snapshot.entitlement.digest,
      observed_at: new Date().toISOString(), branch_bindings: [], modules_installed: [], root_company_id: 1 } as never })
  }
  /** A paid period changes nothing the workspace runs, so the worker alone moves the subscription on to it. */
  const rollOver = async () => { for (let i = 0; i < 3; i++) await processFulfillmentOutbox(pool, { limit: 1000 }) }
  const renew = (subscriptionId: string) => generateRenewals(pool, { now: new Date(), returnOrigin: fixedReturnOrigin('https://liwan.test'), subscription_id: subscriptionId })

  const owner = await vendor(['owner']), sales = await vendor(['sales_manager'])
  const draft = (customerId: string, over: Partial<AgreementTerms> = {}) => sales('POST', '/agreements', { customer_id: customerId, terms: terms(over) })
  const issue = (agreement: { id: string; edit_revision: number }, key: string = randomUUID()) => sales('POST', `/agreements/${agreement.id}/issue`, { edit_revision: agreement.edit_revision, idempotency_key: key })
  /** Drafts and issues in one go; the answer is the issue's. */
  async function sell(customerId: string, over: Partial<AgreementTerms> = {}): Promise<Answer> {
    const made = await draft(customerId, over)
    return made.status === 201 ? issue(made.body) : made
  }
  /** A customer that paid for these terms and runs them. */
  async function running(over: Partial<AgreementTerms> = {}) {
    const c = await customer(), sold = await sell(c.id, over)
    if (sold.status !== 201) throw new Error(`sale refused: ${JSON.stringify(sold.body)}`)
    await pay(sold.body.order.id)
    await deliver(sold.body.order.id)
    return { ...c, agreement: sold.body.agreement, order: sold.body.order }
  }
  /** Moves the deal to that day. The open vendor sessions move with it, as if signed in that morning. */
  async function day(date: string) {
    const now = new Date(`${date}T09:00:00+03:00`)
    vi.setSystemTime(now)
    await pool.query("UPDATE vendor_sessions SET last_seen_at=$1,step_up_at=$1,expires_at=$1::timestamptz+interval '8 hours' WHERE account_id=ANY($2)", [now, [owner.account, sales.account]])
  }
  const ordersOf = async (customerId: string) => (await pool.query('SELECT * FROM orders WHERE customer_id=$1 ORDER BY created_at', [customerId])).rows
  const statusOf = async (id: string) => (await row('SELECT status FROM agreements WHERE id=$1', id)).status
  const stepsOf = async (customerId: string) => (await pool.query("SELECT step FROM audit_events WHERE step LIKE 'agreement.%' AND customer_id=$1 ORDER BY created_at,id", [customerId])).rows.map(r => r.step)
  /** Runs the renewals and answers every renewal order of the customer so far. */
  async function renewed(customerId: string) {
    await renew((await subscription(customerId)).id)
    return { orders: (await pool.query("SELECT o.* FROM orders o JOIN renewals r ON r.order_id=o.id WHERE o.customer_id=$1 AND o.kind='renewal' ORDER BY o.created_at,r.period_start", [customerId])).rows }
  }
  const withdraw = (id: string, reason = 'Customer changed its mind') => sales('POST', `/agreements/${id}/withdraw`, { edit_revision: 1, reason })
  const setGuide = (items = guide()) => owner('PUT', '/guide-prices', { items, reason: 'Agreement tests' })
  const close = () => new Promise<void>(resolve => server.close(() => resolve()))
  return { release, origin, vendor, tenant, terms, guide, setGuide, customer, row, subscription, invoiceOf, amounts, pay, deliver, rollOver, renew, owner, sales, draft, issue, sell, running, day, ordersOf, statusOf, stepsOf, renewed, withdraw, close }
}
export type AgreementStage = Awaited<ReturnType<typeof agreementStage>>
