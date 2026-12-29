import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { platformAttentionSchema } from '@liwan/commercial-contracts/platform/read'
import { attention } from '../../../commercial/attention.js'
import { migrate } from '../../../db.js'
import { beat } from '../../../service-health.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { backdateBeat } from '../../../__tests__/service-health-helpers.js'
import { identityOf } from '../../__tests__/helpers.js'
import { ATTENTION_ROUTES } from '../attention.js'
import { runReadOnly } from './read-only-pool.js'
import { askAs, auditRows, expectInvalidInput, expectNoMarker, expectRefusedWithoutCapability, grantedActor, insertCustomer, insertWorkspace, marker } from './workspace-fixtures.js'

const PATH = '/v1/platform/attention'
const [route] = ATTENTION_ROUTES

describe.skipIf(!url)('platform read: attention (live PostgreSQL)', () => {
  // A database of its own: the list is capped, and other suites leave hundreds of customers needing setup in the shared one.
  const dbName = `liwan_control_scratch_platattn${randomUUID().slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let created = false
  const secret = marker('provider-text')
  let tenant: string, customer: string, invoices: string[]

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName), max: 6 })
    await migrate(pool)
    tenant = await insertWorkspace(pool)
    customer = await insertCustomer(pool, tenant, ['Overdue customer', 'Manager', `${randomUUID()}@example.test`, 'digest'])
    const subscription = randomUUID()
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state,renewal_failure,renewal_failed_at) VALUES($1,$2,$3,'past_due',$4,now())", [subscription, customer, tenant, `provider said ${secret}`])
    // One invoice past its due date and one whose transfer the customer says it sent.
    invoices = [randomUUID(), randomUUID()]
    for (const [index, id] of invoices.entries()) await pool.query(`INSERT INTO invoices(id,customer_id,subscription_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,issued_at,due_at)
      VALUES($1,$2,$3,'renewal','issued','SAR',2,100,15,115,$4,$5,now() - interval '20 days',now() - interval '12 days')`, [id, customer, subscription, `2026-0${index + 1}-01`, `2026-0${index + 2}-01`])
    await pool.query('INSERT INTO bank_transfer_claims(invoice_id,value_date) VALUES($1,current_date)', [invoices[1]])
    // An owner alert about money that no channel delivered.
    await pool.query("INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload,status,processed_at) VALUES($1,'vendor.alert',$2,$3,$4,'failed',now())",
      [randomUUID(), customer, randomUUID(), JSON.stringify({ event: 'payment_overdue', customer_id: customer, error: `email: ${secret}` })])
    await beat(pool, 'shared_worker', { startedAt: new Date(Date.now() - 3_600_000) })
    await backdateBeat(pool, 'shared_worker', 600_000)
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE IF EXISTS ${dbName} WITH (FORCE)`) } finally { await admin.end() }
  })

  it('refuses an actor without the capability with 403 and a refused audit row', async () => {
    await expectRefusedWithoutCapability(pool, PATH, 'attention.list', null)
  })

  it('lists what needs a technician and never a billing item, count, invoice or provider text', async () => {
    // The vendor's billing view of the same database does hold the billing items.
    expect((await attention(pool, true)).items.map(item => item.kind)).toEqual(expect.arrayContaining(['past_due', 'bank_transfer_claimed']))
    const actor = await grantedActor(pool)
    const answer = await askAs(pool, actor, PATH)
    expect(answer.status).toBe(200)
    const data = platformAttentionSchema.parse(answer.data)
    expect(data.items.map(item => [item.kind, item.name, item.detail])).toEqual([
      ['service_down', 'shared_worker', 'stale'], ['renewal_failed', 'Overdue customer', null], ['alert_failed', 'Overdue customer', null],
    ])
    expect(data.items[1]).toMatchObject({ customer_id: customer, workspace_id: tenant, operation_id: null })
    expect(data.total).toBe(3)
    expectNoMarker(answer.data, [secret, 'past_due', 'bank_transfer_claimed', 'payment_overdue', 'invoice', 'counts', ...invoices])
    expect((await auditRows(pool, actor)).map(row => [row.route, row.target, row.result])).toEqual([['attention.list', null, 'authorized'], ['attention.list', null, 'succeeded']])
  })

  it('runs on a pool that refuses every statement that is not a read', async () => {
    expect((await runReadOnly(route!, pool, PATH)).answer.status).toBe(200)
  })

  it('takes no input: an unknown key is refused with 422', async () => {
    await expectInvalidInput(pool, await grantedActor(pool), PATH, { include_billing: true })
  })
})

// `detail` comes from many writers, so the filter is proved on a pool that answers with chosen rows.
describe('platform read: attention detail', () => {
  const id = randomUUID()
  const row = (kind: string, detail: string | null) => ({ kind, customer_id: id, tenant_id: id, operation_id: null, invoice_id: null, name: 'Customer', since: '2026-12-22T10:00:00Z', detail })
  const run = async (rows: unknown[]) => {
    const pool = {
      async query(sql: string) {
        if (sql.includes('service_health_states') && !sql.startsWith('WITH')) return { rows: [] }
        if (sql.startsWith('WITH')) return { rows: [{ total: rows.length, items: rows }] }
        return { rows: [{ subscriptions_active: 1, subscriptions_pending: 1, past_due: null, stalled: 0, setup_required: 0, renewals: 0 }] }
      },
    } as unknown as Pool
    const answer = await route!.handler({ pool, actor: { ...identityOf(1), grant_id: randomUUID(), capability: 'workspaces.read' }, match: [] as unknown as RegExpExecArray, input: {} })
    return platformAttentionSchema.parse(answer.data).items.map(item => item.detail)
  }

  it('keeps closed codes', async () => {
    expect(await run([
      row('suspension_undelivered', '6'), row('operation_failed', 'tenant.entitle'), row('free_base_blocked', 'pending_order_not_cancelled:lock_pending'),
      row('alert_failed', 'workspace_late: email: smtp down'), row('tenant_deletion_stuck', 'delete_cards:payment_token_operator_required method=pm-1 key=k-1. Delete the card by hand'),
      row('setup_required', null),
    ])).toEqual(['6', 'tenant.entitle', 'pending_order_not_cancelled:lock_pending', 'workspace_late', 'delete_cards:payment_token_operator_required', null])
  })

  it('drops free text and the event of an alert about money', async () => {
    expect(await run([
      row('renewal_failed', 'duplicate key value violates unique constraint'), row('notice_failed', '550 5.1.1 <a@example.test> rejected'),
      row('alert_failed', 'bank_transfer_claimed: telegram: timeout'), row('alert_failed', 'payment_received'), row('onboarding_needs_intervention', 'host.example.test'.repeat(2)),
    ])).toEqual([null, null, null, null, null])
  })
})
