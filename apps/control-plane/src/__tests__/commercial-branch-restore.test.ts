import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { seedBranches, settleAgreement, url } from './commercial-helpers.js'
import { dealDesk, type DealDesk } from './helpers/agreements.js'
import { customerHttp } from '../commercial/customer-http.js'
import { applyReceipt, processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { getSubscription } from '../commercial/subscriptions.js'
import { listBranches } from '../commercial/branches.js'

const suite = url ? describe : describe.skip
suite('restoring an archived branch is a free order of the tenant, end to end', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  const config = { installationId: 'restore-vendor', key: 'vendor-test-key-'.repeat(4), customerCommercialIssuer: 'restore-customer', customerCommercialServiceKey: 'customer-test-key-'.repeat(4) } as never
  let desk: DealDesk

  beforeAll(async () => { desk = await dealDesk(pool, { grace_days: 2 }) })
  afterAll(async () => { await pool.end() })

  /** A running customer with a tenant: HQ, one free and one paid extra branch, the paid one ('Branch 2') archived by the tenant itself. */
  async function scenario() {
    const tenant = randomUUID(), customer = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Restore','saas','dedicated_managed',$2,true)", [tenant, slug])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.restore.test`, `liwan_scratch_${tenant.replaceAll('-', '')}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, 'Restore customer', tenant, 'Manager', 'restore@example.test'])
    const { order } = await desk.sell(customer, { recurring_minor: 10000, extra_branches: 2 })
    await pool.query("UPDATE orders SET payment_state='paid',fulfillment_state='applied' WHERE id=$1", [order.id])
    await pool.query("UPDATE invoices SET status='paid',paid_at=now() WHERE order_id=$1", [order.id])
    await pool.query("UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,state='active',renewal_at='2026-12-01',revision=revision+1 WHERE id=$1", [order.subscription_id])
    await settleAgreement(pool, order.subscription_id)
    await pool.query("INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,odoo_company_id) VALUES($1,$2,$3,'HQ','hq','included','active',10)", [randomUUID(), order.subscription_id, tenant])
    await seedBranches(pool, order.subscription_id, { tenant, count: 2, free: 1 })
    const toArchive = (await listBranches(pool, order.subscription_id)).items.find(b => b.name === 'Branch 2')!
    const archiveOrder = (await change({ tenant, subscription: order.subscription_id }, { archive: [toArchive.id] })).data.order
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1", [archiveOrder.id])
    await pool.query("UPDATE subscriptions SET applied_revision_id=target_revision_id,target_revision_id=NULL,revision=revision+1 WHERE id=$1", [order.subscription_id])
    await pool.query("UPDATE commercial_branches SET state='archived',archived_at=now() WHERE id=$1", [toArchive.id])
    const branches = (await listBranches(pool, order.subscription_id)).items
    return { tenant, customer, subscription: order.subscription_id as string, active: branches.find(b => b.name === 'Branch 1')!, archived: branches.find(b => b.name === 'Branch 2')! }
  }
  /** The signed customer route, as the web server calls it. */
  async function route(s: { tenant: string }, path: string, body: unknown, capabilities = ['subscription.manage', 'branches.manage']) {
    const raw = JSON.stringify(body)
    const header = Buffer.from(JSON.stringify({ actor_id: '7', kind: 'customer', tenant_id: s.tenant, capabilities })).toString('base64')
    const signed = signServiceRequest({ method: 'POST', path, body: `liwan-principal:${header}\n${raw}`, actor: 7, issuer: 'restore-customer', key: 'customer-test-key-'.repeat(4) })
    return await customerHttp(pool, config, { method: 'POST', path, raw, headers: { ...signed, 'x-liwan-principal': header, 'content-type': 'application/json' } as never }) as { status: number; data: any }
  }
  async function change(s: { tenant: string; subscription: string }, body: object, over: object = {}) {
    const { revision } = (await pool.query('SELECT revision FROM subscriptions WHERE id=$1', [s.subscription])).rows[0]
    return route(s, '/v1/customer/branches', { expected_subscription_revision: revision, idempotency_key: randomUUID(), ...body, ...over })
  }
  const restore = (s: Awaited<ReturnType<typeof scenario>>, ids: string[]) => change(s, { restore: ids })

  it('refuses an active branch, an unknown one, a mixed request, a taken name, and the places', async () => {
    const s = await scenario()
    await expect(restore(s, [s.active.id])).rejects.toMatchObject({ status: 409, code: 'branch_not_archived' })
    await expect(restore(s, [randomUUID()])).rejects.toMatchObject({ status: 404, code: 'branch_not_found' })
    await expect(change(s, { restore: [s.archived.id], add: [{ name: 'Other' }] })).rejects.toMatchObject({ status: 422, code: 'mixed_branch_change_unsupported' })
    await pool.query("INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state) VALUES($1,$2,$3,'branch 2','extra','paid','active')", [randomUUID(), s.subscription, s.tenant])
    await expect(restore(s, [s.archived.id])).rejects.toMatchObject({ status: 409, code: 'branch_name_taken' })
    // Two places are sold: with both taken by active branches a restore goes over them, and reserves nothing.
    const t = await scenario()
    await pool.query("INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state) VALUES($1,$2,$3,'Third','extra','paid','active')", [randomUUID(), t.subscription, t.tenant])
    await expect(restore(t, [t.archived.id])).rejects.toMatchObject({ status: 403, code: 'self_change_disabled' })
    expect((await listBranches(pool, t.subscription)).items.find(b => b.id === t.archived.id)).toMatchObject({ state: 'archived' })
  })

  it('creates a branch_restore order, pins the restore in the snapshot and reserves the branch', async () => {
    const s = await scenario()
    const key = randomUUID()
    const { revision } = (await pool.query('SELECT revision FROM subscriptions WHERE id=$1', [s.subscription])).rows[0]
    const body = { restore: [s.archived.id], expected_subscription_revision: revision, idempotency_key: key }
    const { order } = (await change(s, body)).data
    expect(order).toMatchObject({ kind: 'branch_restore', payment_state: 'not_required', due_now: { minor: 0 } })
    const snapshot = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [order.target_revision_id])).rows[0].snapshot
    expect(snapshot).toMatchObject({ branch_archive_ids: [], branch_restore_ids: [s.archived.id], extra_branch_count: 2 })
    expect((await listBranches(pool, s.subscription)).items.find(b => b.id === s.archived.id)).toMatchObject({ state: 'pending', odoo_company_id: 12, archived_at: null, order_id: order.id, billing: 'paid' })
    // The customer view never shows the pinned lists, nor what only the control plane reads.
    const target = Object.keys((await getSubscription(pool, s.customer)).target ?? {})
    for (const hidden of ['branch_restore_ids', 'pricing', 'recurring_minor', 'limits', 'sold_as']) expect(target).not.toContain(hidden)
    // A resent call replays the order and reserves nothing twice.
    expect((await change(s, body)).data.replay).toBe(true)
  })

  it('a restore reaches Odoo as a restore (not a create), and the receipt activates the same company', async () => {
    const s = await scenario()
    const { order } = (await restore(s, [s.archived.id])).data
    await processFulfillmentOutbox(pool, { limit: 1000 })
    const job = (await pool.query("SELECT payload FROM shared_jobs WHERE payload->'authority'->>'order_id'=$1", [order.id])).rows[0].payload
    expect(job.authority.branches).toEqual({ apply: [], archive: [], restore: [s.archived.id] })
    const digest = (await pool.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [order.target_revision_id])).rows[0].snapshot.entitlement.digest
    const database = job.binding.database
    await applyReceipt(pool, { order_id: order.id, receipt: { order_id: order.id, tenant_id: database, database, target_revision_id: order.target_revision_id, observed_entitlement_digest: digest,
      observed_at: new Date().toISOString(), branch_bindings: [{ branch_id: s.archived.id, odoo_company_id: 12 }], modules_installed: [] } as never })
    expect((await listBranches(pool, s.subscription)).items.find(b => b.id === s.archived.id)).toMatchObject({ state: 'active', odoo_company_id: 12 })
    expect((await pool.query('SELECT fulfillment_state FROM orders WHERE id=$1', [order.id])).rows[0].fulfillment_state).toBe('applied')
    expect((await pool.query('SELECT applied_revision_id,target_revision_id FROM subscriptions WHERE id=$1', [s.subscription])).rows[0]).toEqual({ applied_revision_id: order.target_revision_id, target_revision_id: null })
  })
})
