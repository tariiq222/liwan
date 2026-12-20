import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { CHANGE_REQUEST_OPEN_LIMIT, type VendorRole } from '@liwan/commercial-contracts'
import { migrate } from '../db.js'
import { createApp } from '../http.js'
import { CONTACT_NOTICE_KIND } from '../public-site/contact-requests.js'
import { deleteLeadsOfCustomer } from '../leads/lead-deletion.js'
import { storeChangeRequest } from '../leads/change-requests.js'
import { changeRequestBodySchema } from '@liwan/commercial-contracts'
import { TEST_KEY as key, vendorSession } from './helpers/vendor-session.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
if (url) {
  const parsed = new URL(url)
  if (!['127.0.0.1', 'localhost', '::1'].includes(parsed.hostname) || !/^liwan_control_scratch_[a-z0-9]+$/.test(parsed.pathname.slice(1))) throw new Error('CONTROL_TEST_DATABASE_URL must select a unique loopback liwan_control_scratch database')
}
const issuer = 'vendor-scratch'
const config = { installationId: issuer, key, customerCommercialIssuer: 'customer-change-request', customerCommercialServiceKey: 'customer-test-key-'.repeat(4),
  inventoryPath: '', repositoryRoot: '/nonexistent', python: 'python3', stateDir: '/nonexistent-state' }

// The tenant asks for a change; the request is a lead under its customer. Nothing personal may reach an audit row.
const MESSAGE = 'We need forty more users and the finance application'
const ADMIN = { name: 'Huda Al-Otaibi', login: 'huda.otaibi@tenant-co.example' }

if (!url) describe.skip('tenant change request (requires CONTROL_TEST_DATABASE_URL)', () => {})
else describe('tenant change request', () => {
  const pool = new Pool({ connectionString: url })
  let server: ReturnType<ReturnType<typeof createApp>['listen']>
  let origin = ''
  const sessions = {} as Record<VendorRole, Awaited<ReturnType<typeof vendorSession>>>
  beforeAll(async () => {
    await migrate(pool)
    for (const role of ['owner', 'sales_manager', 'finance'] as const) sessions[role] = await vendorSession(pool, issuer, [role], { stepUp: false })
    server = createApp(pool, config).listen(0, '127.0.0.1')
    await new Promise<void>(resolve => server.once('listening', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('missing address')
    origin = `http://127.0.0.1:${address.port}`
  })
  afterAll(async () => { await new Promise<void>(resolve => server.close(() => resolve())); await pool.end() })

  async function tenantCustomer(adminLogin: string | null = ADMIN.login) {
    const tenant = randomUUID(), customer = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Change request','saas','dedicated_managed',$2,true)", [tenant, `cr-${tenant}`])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, `Tenant Co ${customer.slice(0, 6)}`, tenant, ADMIN.name, adminLogin])
    return { tenant, customer }
  }
  async function asTenant(tenant: string, body: unknown, o: { capabilities?: string[]; issuerName?: string; path?: string } = {}) {
    const path = o.path ?? '/v1/customer/change-request', raw = JSON.stringify(body)
    const principal = Buffer.from(JSON.stringify({ actor_id: '7', kind: 'customer', tenant_id: tenant, capabilities: o.capabilities ?? ['subscription.manage'] })).toString('base64')
    const signed = signServiceRequest({ method: 'POST', path, body: `liwan-principal:${principal}\n${raw}`, actor: 7, issuer: o.issuerName ?? config.customerCommercialIssuer, key: config.customerCommercialServiceKey })
    const res = await fetch(origin + path, { method: 'POST', headers: { ...signed, 'x-liwan-principal': principal, 'content-type': 'application/json' }, body: raw })
    const text = await res.text()
    return { status: res.status, body: text ? JSON.parse(text) : undefined }
  }
  async function vendor(role: VendorRole, method: string, path: string, body?: unknown) {
    const raw = body === undefined ? '' : JSON.stringify(body)
    const res = await fetch(origin + path, { method, headers: { ...sessions[role].headers(method, path, raw), 'content-type': 'application/json' }, body: raw || undefined })
    const text = await res.text()
    return { status: res.status, body: text ? JSON.parse(text) : undefined }
  }
  const request = (over: Record<string, unknown> = {}) => ({ idempotency_key: randomUUID(), topics: ['users', 'apps'], message: MESSAGE, lang: 'en', requested: { users: 40, app_ids: ['finance'] }, ...over })
  const leadCount = async (customer: string) => (await pool.query("SELECT count(*)::int AS n FROM public_contact_requests WHERE customer_id=$1 AND source='tenant_change'", [customer])).rows[0].n

  it('stores a request as a lead under the tenant customer, queues the owner notice and audits ids and topics only', async () => {
    const { tenant, customer } = await tenantCustomer()
    const body = request()
    const made = await asTenant(tenant, body)
    expect(made.status).toBe(201)
    expect(made.body).toMatchObject({ status: 'new' })
    const lead = (await vendor('sales_manager', 'GET', `/v1/leads/${made.body.id}`)).body
    expect(lead).toMatchObject({ source: 'tenant_change', status: 'new', assignee: null, name: ADMIN.name, email: ADMIN.login, users: 40, message: MESSAGE, lang: 'en',
      customer: { id: customer }, request: { topics: ['users', 'apps'], requested: { users: 40, app_ids: ['finance'] } } })
    const listed = (await vendor('sales_manager', 'GET', `/v1/leads?customer_id=${customer}&source=tenant_change`)).body
    expect(listed.total).toBe(1); expect(listed.items[0].id).toBe(made.body.id)
    expect((await vendor('sales_manager', 'GET', `/v1/leads?customer_id=${customer}&source=website`)).body.total).toBe(0)
    expect((await pool.query('SELECT count(*)::int AS n FROM commercial_outbox WHERE kind=$1 AND aggregate_id=$2', [CONTACT_NOTICE_KIND, made.body.id])).rows[0].n).toBe(1)
    const audit = (await pool.query("SELECT * FROM audit_events WHERE action='lead.change_requested' AND subject=$1", [made.body.id])).rows
    expect(audit).toHaveLength(1)
    expect(audit[0].metadata).toEqual({ customer_id: customer, topics: ['users', 'apps'] })
    const text = JSON.stringify(audit[0])
    for (const personal of [MESSAGE, ADMIN.name, ADMIN.login]) expect(text).not.toContain(personal)
  })

  it('answers a replay of the same key and body with the same lead and creates no second one', async () => {
    const { tenant, customer } = await tenantCustomer()
    const body = request()
    const first = await asTenant(tenant, body), again = await asTenant(tenant, body)
    expect(first.status).toBe(201); expect(again.status).toBe(200)
    expect(again.body).toEqual(first.body)
    expect(await leadCount(customer)).toBe(1)
    expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='lead.change_requested' AND subject=$1", [first.body.id])).rows[0].n).toBe(1)
  })

  it('refuses the same key with another body and keeps the first request', async () => {
    const { tenant, customer } = await tenantCustomer()
    const body = request()
    expect((await asTenant(tenant, body)).status).toBe(201)
    for (const changed of [{ message: 'Something else' }, { topics: ['storage'] }, { lang: 'ar' }, { requested: { users: 41 } }]) {
      const r = await asTenant(tenant, { ...body, ...changed })
      expect(r.status, JSON.stringify(changed)).toBe(409); expect(r.body.code).toBe('idempotency_conflict')
    }
    expect(await leadCount(customer)).toBe(1)
  })

  it('refuses a fourth open request with 429, and a replay of an earlier one still answers', async () => {
    const { tenant, customer } = await tenantCustomer()
    const first = request()
    for (let i = 0; i < CHANGE_REQUEST_OPEN_LIMIT; i++) expect((await asTenant(tenant, i === 0 ? first : request())).status).toBe(201)
    const over = await asTenant(tenant, request())
    expect(over.status).toBe(429); expect(over.body.code).toBe('too_many_requests')
    expect(await leadCount(customer)).toBe(CHANGE_REQUEST_OPEN_LIMIT)
    expect((await asTenant(tenant, first)).status).toBe(200)
  })

  it('counts three requests in 24 hours even when they are closed, and counts again after a day', async () => {
    const { tenant, customer } = await tenantCustomer()
    for (let i = 0; i < 3; i++) expect((await asTenant(tenant, request())).status).toBe(201)
    await pool.query("UPDATE public_contact_requests SET status='won' WHERE customer_id=$1", [customer])
    expect((await asTenant(tenant, request())).status).toBe(429)
    await pool.query("UPDATE public_contact_requests SET created_at = now() - interval '25 hours' WHERE customer_id=$1", [customer])
    expect((await asTenant(tenant, request())).status).toBe(201)
  })

  it('lets two concurrent requests through only up to the limit', async () => {
    const { tenant, customer } = await tenantCustomer()
    const results = await Promise.all(Array.from({ length: 6 }, () => asTenant(tenant, request())))
    expect(results.filter(r => r.status === 201)).toHaveLength(CHANGE_REQUEST_OPEN_LIMIT)
    expect(results.filter(r => r.status === 429)).toHaveLength(6 - CHANGE_REQUEST_OPEN_LIMIT)
    expect(await leadCount(customer)).toBe(CHANGE_REQUEST_OPEN_LIMIT)
  })

  it('writes only to the signing tenant: another tenant\'s requests and limits are its own, and a foreign issuer is refused', async () => {
    const a = await tenantCustomer(), b = await tenantCustomer('other@tenant-b.example')
    for (let i = 0; i < CHANGE_REQUEST_OPEN_LIMIT; i++) expect((await asTenant(a.tenant, request())).status).toBe(201)
    expect((await asTenant(b.tenant, request())).status).toBe(201)
    expect(await leadCount(a.customer)).toBe(CHANGE_REQUEST_OPEN_LIMIT); expect(await leadCount(b.customer)).toBe(1)
    expect((await pool.query('SELECT email FROM public_contact_requests WHERE customer_id=$1', [b.customer])).rows[0].email).toBe('other@tenant-b.example')
    expect((await asTenant(a.tenant, request(), { issuerName: 'vendor-scratch' })).status).toBe(401)
    expect((await asTenant(randomUUID(), request())).status).toBeGreaterThanOrEqual(400)
    // The caller cannot name its customer.
    expect((await asTenant(a.tenant, { ...request(), customer_id: b.customer })).status).toBe(400)
  })

  describe('whatever state the account is in', () => {
    const seed = async (customer: string, tenant: string, state: string) =>
      pool.query('INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,$4)', [randomUUID(), customer, tenant, state])
    // Trial ended, unpaid and cancelled accounts are read-only: the request is their way back to sales.
    it.each(['pending', 'trialing', 'active', 'past_due', 'suspended', 'cancelled'])('takes a request from a %s subscription', async state => {
      const { tenant, customer } = await tenantCustomer()
      await seed(customer, tenant, state)
      const made = await asTenant(tenant, request())
      expect(made.status).toBe(201)
      expect(await leadCount(customer)).toBe(1)
    })
    it('takes a request from a customer that has no subscription at all', async () => {
      const { tenant, customer } = await tenantCustomer()
      expect((await asTenant(tenant, request())).status).toBe(201)
      expect(await leadCount(customer)).toBe(1)
    })
    it('still applies the same limits, replay and conflict rules to a read-only account', async () => {
      const { tenant, customer } = await tenantCustomer()
      await seed(customer, tenant, 'suspended')
      const first = request()
      expect((await asTenant(tenant, first)).status).toBe(201)
      expect((await asTenant(tenant, first)).status).toBe(200)
      expect((await asTenant(tenant, { ...first, message: 'Another message' })).status).toBe(409)
      for (let i = 1; i < CHANGE_REQUEST_OPEN_LIMIT; i++) expect((await asTenant(tenant, request())).status).toBe(201)
      expect((await asTenant(tenant, request())).status).toBe(429)
      expect(await leadCount(customer)).toBe(CHANGE_REQUEST_OPEN_LIMIT)
    })
    // `deleting` set directly: this suite does not run the deletion runner. The columns satisfy the table's checks.
    const deletion = async (customer: string, state: string) => pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
      VALUES($1,$2,$3,now(),'t',now(),'t',now(),now(),now(),${state === 'deleting' ? 'now()' : 'NULL'},'{}'::jsonb,$4,'not_cancellable','no_subscription')`, [randomUUID(), customer, state, 'a'.repeat(64)])
    it('refuses it only while the workspace is being deleted, and stores nothing then', async () => {
      const waiting = await tenantCustomer()
      await seed(waiting.customer, waiting.tenant, 'suspended')
      await deletion(waiting.customer, 'due')
      expect((await asTenant(waiting.tenant, request())).status).toBe(201)
      const running = await tenantCustomer()
      await seed(running.customer, running.tenant, 'suspended')
      await deletion(running.customer, 'deleting')
      const refused = await asTenant(running.tenant, request())
      expect(refused.status).toBe(409); expect(refused.body.code).toBe('tenant_retiring')
      expect(await leadCount(running.customer)).toBe(0)
    })
  })

  it('refuses a user without subscription.manage and stores nothing', async () => {
    const { tenant, customer } = await tenantCustomer()
    for (const capabilities of [[], ['subscription.read'], ['billing.read', 'branches.manage']]) expect((await asTenant(tenant, request(), { capabilities })).status).toBe(403)
    expect(await leadCount(customer)).toBe(0)
  })

  it('refuses a company with no administrator login with 409 admin_login_required', async () => {
    const { tenant, customer } = await tenantCustomer(null)
    const r = await asTenant(tenant, request())
    expect(r.status).toBe(409); expect(r.body.code).toBe('admin_login_required')
    expect(await leadCount(customer)).toBe(0)
  })

  it.each([
    ['no topics', { topics: [] }], ['a repeated topic', { topics: ['users', 'users'] }], ['an unknown topic', { topics: ['pricing'] }], ['six topics', { topics: ['apps', 'users', 'storage', 'branches', 'other', 'apps'] }],
    ['an empty message', { message: '   ' }], ['a long message', { message: 'x'.repeat(1001) }], ['a bad language', { lang: 'fr' }], ['a bad key', { idempotency_key: 'not-a-uuid' }],
    ['zero users', { requested: { users: 0 } }], ['too many branches', { requested: { extra_branches: 1001 } }], ['a price', { requested: { price: 100 } }], ['an unknown field', { total_minor: 5 }],
  ])('refuses %s with 422', async (_name, over) => {
    const { tenant, customer } = await tenantCustomer()
    expect((await asTenant(tenant, request(over))).status).toBe(422)
    expect(await leadCount(customer)).toBe(0)
  })

  it('accepts the largest allowed request', async () => {
    const { tenant } = await tenantCustomer()
    const r = await asTenant(tenant, request({ topics: ['apps', 'users', 'storage', 'branches', 'other'], message: 'x'.repeat(1000),
      requested: { app_ids: Array.from({ length: 64 }, (_, i) => `app_${i}`), users: 100000, storage_gb: 100000, extra_branches: 1000 } }))
    expect(r.status).toBe(201)
  })

  describe('POST /v1/customer/quotes', () => {
    it('refuses every request that is not an AI balance top-up, whatever it asks for', async () => {
      const { tenant } = await tenantCustomer()
      const base = { kind: 'change', plan_revision_id: randomUUID(), bundle_revision_ids: [], cadence: { unit: 'month', count: 1 }, requested_extra_branches: 3, requested_users: 50, requested_storage_mb: 0 }
      for (const body of [base, { ...base, kind: 'new' }, { ...base, kind: 'new', ai_topup_minor: 2500 }]) {
        const r = await asTenant(tenant, body, { path: '/v1/customer/quotes' })
        expect(r.status, JSON.stringify(body)).toBe(403); expect(r.body.code).toBe('self_change_disabled')
      }
    })
  })

  describe('linking a website lead to a customer', () => {
    const website = async () => {
      const id = randomUUID()
      await pool.query(`INSERT INTO public_contact_requests(id,name,email,company,message,lang) VALUES($1,'Salem','salem@prospect.example','Prospect Co','Hello','ar')`, [id])
      return id
    }
    it('ties it to an existing customer and audits ids only', async () => {
      const { customer } = await tenantCustomer()
      const id = await website()
      const r = await vendor('sales_manager', 'POST', `/v1/leads/${id}/customer`, { revision: 1, customer_id: customer })
      expect(r.status).toBe(201)
      expect(r.body).toMatchObject({ id, revision: 2, source: 'website', customer: { id: customer } })
      const audit = (await pool.query("SELECT metadata FROM audit_events WHERE action='lead.customer_linked' AND subject=$1", [id])).rows
      expect(audit).toEqual([{ metadata: { customer_id: customer, created: false } }])
      expect((await vendor('sales_manager', 'GET', `/v1/leads?customer_id=${customer}`)).body.total).toBe(1)
    })
    it('makes a new customer from the given fields', async () => {
      const id = await website()
      const r = await vendor('owner', 'POST', `/v1/leads/${id}/customer`, { revision: 1, customer: { name: 'Prospect Co', admin_name: 'Salem', admin_login: 'salem@prospect.example' } })
      expect(r.status).toBe(201)
      const made = (await pool.query('SELECT name,admin_login,tenant_id FROM customers WHERE id=$1', [r.body.customer.id])).rows[0]
      expect(made).toEqual({ name: 'Prospect Co', admin_login: 'salem@prospect.example', tenant_id: null })
    })
    it('answers 409 lead_already_linked for a lead that has a customer, 409 conflict for a stale revision, 404 and 422', async () => {
      const { customer } = await tenantCustomer()
      const id = await website()
      expect((await vendor('sales_manager', 'POST', `/v1/leads/${id}/customer`, { revision: 5, customer_id: customer })).body.code).toBe('conflict')
      expect((await vendor('sales_manager', 'POST', `/v1/leads/${id}/customer`, { revision: 1, customer_id: randomUUID() })).status).toBe(404)
      expect((await vendor('sales_manager', 'POST', `/v1/leads/${id}/customer`, { revision: 1 })).status).toBe(422)
      expect((await vendor('sales_manager', 'POST', `/v1/leads/${id}/customer`, { revision: 1, customer_id: customer, customer: { name: 'x' } })).status).toBe(422)
      expect((await vendor('sales_manager', 'POST', `/v1/leads/${randomUUID()}/customer`, { revision: 1, customer_id: customer })).status).toBe(404)
      expect((await vendor('sales_manager', 'POST', `/v1/leads/${id}/customer`, { revision: 1, customer_id: customer })).status).toBe(201)
      const again = await vendor('sales_manager', 'POST', `/v1/leads/${id}/customer`, { revision: 2, customer_id: customer })
      expect(again.status).toBe(409); expect(again.body.code).toBe('lead_already_linked')
      const tenantLead = (await asTenant((await tenantCustomer()).tenant, request())).body.id
      expect((await vendor('sales_manager', 'POST', `/v1/leads/${tenantLead}/customer`, { revision: 1, customer_id: customer })).body.code).toBe('lead_already_linked')
    })
    it('needs both the leads and the tenants grants', async () => {
      const { customer } = await tenantCustomer()
      const id = await website()
      expect((await vendor('finance', 'POST', `/v1/leads/${id}/customer`, { revision: 1, customer_id: customer })).status).toBe(403)
      expect((await pool.query('SELECT customer_id FROM public_contact_requests WHERE id=$1', [id])).rows[0].customer_id).toBeNull()
    })
  })

  describe('deleting a tenant\'s leads', () => {
    it('removes the leads tied to the customer and every lead from its administrator address, in any letter case, and no one else\'s', async () => {
      const login = `owner-${randomUUID()}@tenant-co.example`
      const { tenant, customer } = await tenantCustomer(login)
      const other = await tenantCustomer('someone@else.example')
      await asTenant(tenant, request()); await asTenant(other.tenant, request())
      const insert = async (email: string) => { const id = randomUUID(); await pool.query(`INSERT INTO public_contact_requests(id,name,email,message,lang) VALUES($1,'Site visitor',$2,'Hi','en')`, [id, email]); return id }
      const sameLogin = await insert(login.toUpperCase()), unrelated = await insert('stranger@example.test')
      const linked = await insert('linked@example.test')
      await pool.query('UPDATE public_contact_requests SET customer_id=$2 WHERE id=$1', [linked, customer])
      expect(await deleteLeadsOfCustomer(pool, customer)).toBe(3)
      expect(await leadCount(customer)).toBe(0)
      for (const id of [sameLogin, linked]) expect((await pool.query('SELECT 1 FROM public_contact_requests WHERE id=$1', [id])).rowCount).toBe(0)
      expect((await pool.query('SELECT 1 FROM public_contact_requests WHERE id=$1', [unrelated])).rowCount).toBe(1)
      expect(await leadCount(other.customer)).toBe(1)
    })
    it('deletes by customer alone when the administrator login is already gone', async () => {
      const { tenant, customer } = await tenantCustomer()
      await asTenant(tenant, request())
      await pool.query('UPDATE customers SET admin_login=NULL WHERE id=$1', [customer])
      expect(await deleteLeadsOfCustomer(pool, customer)).toBe(1)
    })
  })

  it('deletes only the leads of the customer being deleted when another customer shares the administrator address', async () => {
    const login = `shared-${randomUUID()}@tenant-co.example`
    const a = await tenantCustomer(login), b = await tenantCustomer(login)
    await asTenant(a.tenant, request()); await asTenant(b.tenant, request())
    const website = randomUUID(); await pool.query(`INSERT INTO public_contact_requests(id,name,email,message,lang) VALUES($1,'Visitor',$2,'Hi','en')`, [website, login])
    const linkedToB = randomUUID(); await pool.query(`INSERT INTO public_contact_requests(id,name,email,message,lang,customer_id) VALUES($1,'Visitor',$2,'Hi','en',$3)`, [linkedToB, login.toUpperCase(), b.customer])
    // A's own request, the website lead tied to no customer, and nothing of B's.
    expect(await deleteLeadsOfCustomer(pool, a.customer)).toBe(2)
    expect(await leadCount(a.customer)).toBe(0)
    expect(await leadCount(b.customer)).toBe(1)
    expect((await pool.query('SELECT 1 FROM public_contact_requests WHERE id=$1', [website])).rowCount).toBe(0)
    expect((await pool.query('SELECT 1 FROM public_contact_requests WHERE id=$1', [linkedToB])).rowCount).toBe(1)
  })

  describe('a customer whose workspace is being deleted', () => {
    const deleting = (customer: string) => pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
      VALUES($1,$2,'deleting',now(),'t',now(),'t',now(),now(),now(),now(),'{}'::jsonb,$3,'not_cancellable','no_subscription')`, [randomUUID(), customer, 'a'.repeat(64)])
    it('takes no lead linked to it, and the lead stays free', async () => {
      const { customer } = await tenantCustomer()
      await deleting(customer)
      const id = randomUUID()
      await pool.query(`INSERT INTO public_contact_requests(id,name,email,company,message,lang) VALUES($1,'Salem','salem@prospect.example','Prospect Co','Hello','ar')`, [id])
      const r = await vendor('sales_manager', 'POST', `/v1/leads/${id}/customer`, { revision: 1, customer_id: customer })
      expect(r.status).toBe(409); expect(r.body.code).toBe('customer_retiring')
      expect((await pool.query('SELECT customer_id FROM public_contact_requests WHERE id=$1', [id])).rows[0].customer_id).toBeNull()
    })
    it('takes no change request even when the deletion started after the route looked: the transaction checks again under the customer lock', async () => {
      const { customer } = await tenantCustomer()
      await deleting(customer)
      // The route's own check is bypassed on purpose: this is the request that passed it before the deletion began.
      await expect(storeChangeRequest(pool, { customerId: customer, actor: '7', body: changeRequestBodySchema.parse(request()) })).rejects.toMatchObject({ status: 409, code: 'tenant_retiring' })
      expect(await leadCount(customer)).toBe(0)
      expect((await pool.query("SELECT count(*)::int AS n FROM commercial_outbox WHERE kind=$1 AND payload->>'request_id' IN (SELECT id::text FROM public_contact_requests WHERE customer_id=$2)", [CONTACT_NOTICE_KIND, customer])).rows[0].n).toBe(0)
    })
  })

  it('applies migration 096 on a database that held leads, keeping their data and the website defaults', async () => {
    const id = randomUUID()
    await pool.query(`INSERT INTO public_contact_requests(id,name,email,message,lang) VALUES($1,'Plain','plain@example.test','Hi','ar')`, [id])
    expect((await pool.query('SELECT source,customer_id,request,idempotency_key,request_digest FROM public_contact_requests WHERE id=$1', [id])).rows[0])
      .toEqual({ source: 'website', customer_id: null, request: null, idempotency_key: null, request_digest: null })
    await expect(pool.query(`INSERT INTO public_contact_requests(id,name,email,message,lang,source) VALUES($1,'x','x@example.test','Hi','ar','tenant_change')`, [randomUUID()])).rejects.toThrow()
  })
})
