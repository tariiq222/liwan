import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import type { VendorRole } from '@liwan/commercial-contracts'
import { migrate } from '../db.js'
import { createApp } from '../http.js'
import { listAudit } from '../audit-feed.js'
import { purgeContactRequests } from '../public-site/contact-requests.js'
import { TEST_KEY as key, vendorAccount, vendorSession } from './helpers/vendor-session.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
if (url) {
  const parsed = new URL(url)
  if (!['127.0.0.1', 'localhost', '::1'].includes(parsed.hostname) || !/^liwan_control_scratch_[a-z0-9]+$/.test(parsed.pathname.slice(1))) throw new Error('CONTROL_TEST_DATABASE_URL must select a unique loopback liwan_control_scratch database')
}
const issuer = 'vendor-scratch'
const config = { installationId: issuer, key, inventoryPath: '', repositoryRoot: '/nonexistent', python: 'python3', stateDir: '/nonexistent-state' }

// Personal data of the seeded lead: none of it may reach an audit row.
const PERSON = { name: 'Zainab Al-Qahtani', email: 'zainab.qahtani@acme-sa.example', mobile: '+966501234567', message: 'We need a quote for forty users', company: 'Acme Trading' }

if (!url) describe.skip('leads inbox (requires CONTROL_TEST_DATABASE_URL)', () => {})
else describe('leads inbox', () => {
  const pool = new Pool({ connectionString: url })
  let server: ReturnType<ReturnType<typeof createApp>['listen']>
  let origin = ''
  const sessions = {} as Record<VendorRole, Awaited<ReturnType<typeof vendorSession>>>
  beforeAll(async () => {
    await migrate(pool)
    await pool.query('TRUNCATE public_contact_requests')
    for (const role of ['owner', 'sales_manager', 'finance', 'product', 'operations', 'support'] as const) sessions[role] = await vendorSession(pool, issuer, [role], { stepUp: false })
    server = createApp(pool, config).listen(0, '127.0.0.1')
    await new Promise<void>(resolve => server.once('listening', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('missing address')
    origin = `http://127.0.0.1:${address.port}`
  })
  afterAll(async () => { await new Promise<void>(resolve => server.close(() => resolve())); await pool.end() })

  async function call(role: VendorRole, method: string, path: string, body?: unknown) {
    const raw = body === undefined ? '' : JSON.stringify(body)
    const res = await fetch(origin + path, { method, headers: { ...sessions[role].headers(method, path, raw), 'content-type': 'application/json' }, body: raw || undefined })
    const text = await res.text()
    return { status: res.status, body: text ? JSON.parse(text) : undefined }
  }
  const seed = async (over: Partial<{ id: string; name: string; company: string | null; created: string }> = {}) => {
    const id = over.id ?? randomUUID()
    await pool.query(`INSERT INTO public_contact_requests(id,created_at,name,email,company,mobile,users,message,lang) VALUES($1,COALESCE($6::timestamptz, now()),$2,$3,$4,$5,40,$7,'ar')`,
      [id, over.name ?? PERSON.name, PERSON.email, over.company === undefined ? PERSON.company : over.company, PERSON.mobile, over.created ?? null, PERSON.message])
    return id
  }

  describe('server refusals per role', () => {
    it.each([['finance'], ['product'], ['operations'], ['support']] as const)('refuses %s on every leads route', async role => {
      const id = await seed()
      for (const [method, path, body] of [['GET', '/v1/leads'], ['GET', '/v1/leads/assignees'], ['GET', `/v1/leads/${id}`], ['PATCH', `/v1/leads/${id}`, { revision: 1, status: 'contacted' }]] as const) {
        const r = await call(role, method, path, body)
        expect(r.status, `${method} ${path}`).toBe(403)
        expect(r.body.code).toBe('forbidden')
      }
      expect((await pool.query('SELECT status,revision FROM public_contact_requests WHERE id=$1', [id])).rows[0]).toEqual({ status: 'new', revision: 1 })
    })
    it.each([['sales_manager'], ['owner']] as const)('lets %s read and update', async role => {
      const id = await seed()
      expect((await call(role, 'GET', '/v1/leads')).status).toBe(200)
      expect((await call(role, 'GET', `/v1/leads/${id}`)).status).toBe(200)
      expect((await call(role, 'PATCH', `/v1/leads/${id}`, { revision: 1, status: 'contacted' })).status).toBe(200)
    })
    it('refuses what the sales manager lacks on other routes', async () => {
      for (const path of ['/v1/audit', '/v1/admin/accounts', '/v1/commercial/analytics', '/v1/platform/ai-provider']) expect((await call('sales_manager', 'GET', path)).status, path).toBe(403)
    })
  })

  describe('invoice reading', () => {
    it('lets owner, finance and sales manager read invoices and refuses the others', async () => {
      for (const role of ['owner', 'finance', 'sales_manager'] as const) expect((await call(role, 'GET', '/v1/commercial/invoices')).status, role).toBe(200)
      for (const role of ['product', 'operations', 'support'] as const) expect((await call(role, 'GET', '/v1/commercial/invoices')).status, role).toBe(403)
    })
    it('keeps settling, refunding and settings with billing.manage', async () => {
      const id = randomUUID()
      const forbidden: [string, string, unknown][] = [
        ['POST', `/v1/commercial/invoices/${id}/bank-transfer`, { reference: 'R1', amount: 1, value_date: '2026-12-01' }],
        ['POST', `/v1/commercial/invoices/${id}/refund-request`, { reason: 'because' }],
        ['POST', `/v1/commercial/invoices/${id}/void`, { reason: 'because', outcome: 'free_base' }],
        ['PATCH', '/v1/commercial/billing-settings', {}],
      ]
      for (const [method, path, body] of forbidden) expect((await call('sales_manager', method, path, body)).status, `${method} ${path}`).toBe(403)
    })
  })

  describe('listing', () => {
    it('filters by status, assignee and text and pages with a total', async () => {
      await pool.query('TRUNCATE public_contact_requests')
      const ids = [] as string[]
      for (let i = 0; i < 27; i++) ids.push(await seed({ name: `Lead ${String(i).padStart(2, '0')}`, company: i === 3 ? 'Special Co' : null, created: new Date(Date.UTC(2026, 11, 1, 0, i)).toISOString() }))
      const first = (await call('sales_manager', 'GET', '/v1/leads')).body
      expect(first.total).toBe(27); expect(first.items).toHaveLength(25); expect(first.items[0].name).toBe('Lead 26')
      expect((await call('sales_manager', 'GET', '/v1/leads?page=2')).body.items).toHaveLength(2)
      expect((await call('sales_manager', 'GET', '/v1/leads?q=special')).body.total).toBe(1)
      const { body: { items } } = await call('sales_manager', 'GET', '/v1/leads/assignees')
      expect(items.map((a: { id: number }) => a.id)).toContain(sessions.sales_manager.accountId)
      expect((await call('sales_manager', 'PATCH', `/v1/leads/${ids[3]}`, { revision: 1, status: 'qualified', assignee_id: sessions.sales_manager.accountId })).status).toBe(200)
      expect((await call('sales_manager', 'GET', '/v1/leads?status=qualified')).body.total).toBe(1)
      expect((await call('sales_manager', 'GET', `/v1/leads?assignee=${sessions.sales_manager.accountId}`)).body.total).toBe(1)
      expect((await call('sales_manager', 'GET', '/v1/leads?assignee=unassigned')).body.total).toBe(26)
      expect((await call('sales_manager', 'GET', '/v1/leads?status=bogus')).status).toBe(422)
    })
    it('offers display names only as assignees, never an e-mail, and only holders of the leads grant', async () => {
      const { body } = await call('owner', 'GET', '/v1/leads/assignees')
      const ids = body.items.map((a: { id: number }) => a.id)
      expect(ids).toContain(sessions.owner.accountId)
      expect(ids).not.toContain(sessions.finance.accountId)
      for (const item of body.items) expect(Object.keys(item).sort()).toEqual(['display_name', 'id'])
    })
  })

  describe('assignee choices', () => {
    it('offers, for the filter only, accounts that still hold a lead but lost the grant or were disabled, by display name only', async () => {
      const lost = await vendorAccount(pool, ['finance'])
      const disabled = await vendorAccount(pool, ['sales_manager'])
      await pool.query("UPDATE vendor_accounts SET status='disabled', display_name='Disabled holder' WHERE id=$1", [disabled])
      await pool.query("UPDATE vendor_accounts SET display_name='Lost the grant' WHERE id=$1", [lost])
      const idLost = await seed(), idDisabled = await seed()
      await pool.query('UPDATE public_contact_requests SET assigned_to=$2 WHERE id=$1', [idLost, lost])
      await pool.query('UPDATE public_contact_requests SET assigned_to=$2 WHERE id=$1', [idDisabled, disabled])
      const assign = (await call('sales_manager', 'GET', '/v1/leads/assignees')).body.items.map((a: { id: number }) => a.id)
      expect(assign).not.toContain(lost); expect(assign).not.toContain(disabled)
      const filter = (await call('sales_manager', 'GET', '/v1/leads/assignees?for=filter')).body
      expect(filter.items.map((a: { id: number }) => a.id)).toEqual(expect.arrayContaining([lost, disabled, sessions.sales_manager.accountId]))
      for (const item of filter.items) expect(Object.keys(item).sort()).toEqual(['display_name', 'id'])
      expect((await call('sales_manager', 'GET', '/v1/leads/assignees?for=everyone')).status).toBe(422)
    })
  })

  describe('update', () => {
    it('writes an audit row in the same transaction with no personal data', async () => {
      const id = await seed()
      const r = await call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 1, status: 'contacted', assignee_id: sessions.owner.accountId })
      expect(r.status).toBe(200)
      expect(r.body).toMatchObject({ status: 'contacted', revision: 2, assignee: { id: sessions.owner.accountId } })
      const rows = (await pool.query("SELECT * FROM audit_events WHERE action='lead.updated' AND subject=$1", [id])).rows
      expect(rows).toHaveLength(1)
      expect(rows[0].actor).toBe(`account:${sessions.sales_manager.accountId}`)
      expect(rows[0].metadata).toEqual({ from_status: 'new', to_status: 'contacted', from_assignee: null, to_assignee: sessions.owner.accountId })
      const text = JSON.stringify(rows[0])
      for (const value of Object.values(PERSON)) expect(text).not.toContain(value)
      expect(text).not.toMatch(/email|mobile|\+966/i)
    })
    it('writes no audit row for a change that changes nothing, and keeps the revision', async () => {
      const id = await seed()
      expect((await call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 1, status: 'new' })).body.revision).toBe(1)
      expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE subject=$1", [id])).rows[0].n).toBe(0)
    })
    it('answers 409 to a stale revision and changes nothing', async () => {
      const id = await seed()
      expect((await call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 1, status: 'contacted' })).status).toBe(200)
      const stale = await call('owner', 'PATCH', `/v1/leads/${id}`, { revision: 1, status: 'lost' })
      expect(stale.status).toBe(409); expect(stale.body.code).toBe('conflict')
      expect((await pool.query('SELECT status,revision FROM public_contact_requests WHERE id=$1', [id])).rows[0]).toEqual({ status: 'contacted', revision: 2 })
    })
    it('lets exactly one of two concurrent edits of one revision win', async () => {
      const id = await seed()
      const results = await Promise.all([call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 1, status: 'qualified' }), call('owner', 'PATCH', `/v1/leads/${id}`, { revision: 1, status: 'lost' })])
      expect(results.map(r => r.status).sort()).toEqual([200, 409])
      expect((await pool.query('SELECT revision FROM public_contact_requests WHERE id=$1', [id])).rows[0].revision).toBe(2)
      expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='lead.updated' AND subject=$1", [id])).rows[0].n).toBe(1)
    })
    it('refuses an assignee who cannot work leads, an empty change and unknown fields', async () => {
      const id = await seed()
      expect((await call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 1, assignee_id: sessions.finance.accountId })).status).toBe(422)
      expect((await call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 1 })).status).toBe(422)
      expect((await call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 1, status: 'won', name: 'x' })).status).toBe(422)
      expect((await call('sales_manager', 'PATCH', `/v1/leads/${randomUUID()}`, { revision: 1, status: 'won' })).status).toBe(404)
    })
    it('keeps an assignee who can no longer take leads when only the status is saved, and still refuses assigning to them', async () => {
      const former = await vendorAccount(pool, ['sales_manager'])
      const id = await seed()
      await pool.query('UPDATE public_contact_requests SET assigned_to=$2 WHERE id=$1', [id, former])
      await pool.query("DELETE FROM vendor_account_roles WHERE account_id=$1", [former])
      const r = await call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 1, status: 'qualified' })
      expect(r.status).toBe(200)
      expect(r.body.assignee.id).toBe(former)
      expect((await call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 2, status: 'won', assignee_id: former })).status).toBe(200)
      const other = await seed()
      expect((await call('sales_manager', 'PATCH', `/v1/leads/${other}`, { revision: 1, assignee_id: former })).status).toBe(422)
    })
    it('unassigns with null', async () => {
      const id = await seed()
      await call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 1, assignee_id: sessions.owner.accountId })
      const r = await call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 2, assignee_id: null })
      expect(r.body.assignee).toBeNull()
    })
  })

  it('resolves a lead as an audit subject without naming it', async () => {
    const id = await seed()
    await call('sales_manager', 'PATCH', `/v1/leads/${id}`, { revision: 1, status: 'won' })
    const feed = await listAudit(pool, { action: 'lead.updated' })
    const event = feed.items.find(item => item.subject === id)!
    expect(event.subject_ref).toMatchObject({ kind: 'lead', name: null })
    expect(JSON.stringify(event)).not.toContain(PERSON.email)
  })

  it('still deletes leads past retention when they are assigned', async () => {
    const id = await seed({ created: '2020-01-01T00:00:00Z' })
    await pool.query('UPDATE public_contact_requests SET assigned_to=$2, status=$3 WHERE id=$1', [id, sessions.owner.accountId, 'won'])
    expect(await purgeContactRequests(pool)).toBeGreaterThanOrEqual(1)
    expect((await pool.query('SELECT 1 FROM public_contact_requests WHERE id=$1', [id])).rowCount).toBe(0)
  })

  it('keeps the public intake columns working with the defaults', async () => {
    const id = await seed()
    expect((await pool.query('SELECT status,assigned_to,revision,updated_at IS NOT NULL AS stamped FROM public_contact_requests WHERE id=$1', [id])).rows[0]).toEqual({ status: 'new', assigned_to: null, revision: 1, stamped: true })
  })

  describe('migration 094', () => {
    it('carries stored customer_success grants forward as sales_manager and keeps the role check', async () => {
      const account = await vendorAccount(pool, ['finance'])
      // Put the database back to the shape it had before 094, then let migrate() apply the real file.
      await pool.query("DELETE FROM vendor_account_roles WHERE role='sales_manager'")
      await pool.query('ALTER TABLE vendor_account_roles DROP CONSTRAINT vendor_account_roles_role_check')
      await pool.query("ALTER TABLE vendor_account_roles ADD CONSTRAINT vendor_account_roles_role_check CHECK (role IN ('owner','customer_success','finance','product','operations','support'))")
      await pool.query("INSERT INTO vendor_account_roles(account_id,role) VALUES($1,'customer_success')", [account])
      await pool.query('ALTER TABLE public_contact_requests DROP COLUMN status, DROP COLUMN assigned_to, DROP COLUMN revision, DROP COLUMN updated_at')
      await pool.query('DELETE FROM schema_migrations WHERE version=94')
      expect((await migrate(pool)).after).toBeGreaterThanOrEqual(94)
      expect((await pool.query('SELECT role FROM vendor_account_roles WHERE account_id=$1 ORDER BY role', [account])).rows.map(r => r.role)).toEqual(['finance', 'sales_manager'])
      await expect(pool.query("INSERT INTO vendor_account_roles(account_id,role) VALUES($1,'customer_success')", [account])).rejects.toThrow()
      expect((await pool.query("SELECT count(*)::int AS n FROM vendor_account_roles WHERE role='customer_success'")).rows[0].n).toBe(0)
    })
  })
})
