import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { routesB } from '../commercial/routes-b.js'
import { CommercialHttpError } from '../commercial/http-error.js'
import { client, ALL, setup, url, seedAgreement, seedCharge } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
suite('unified vendor client list on PostgreSQL', () => {
  const pool = new Pool({ connectionString: url })
  const api = client(pool)
  const clients = (caps: any[] = ALL) => async (path: string) => {
    const [pathname, search] = path.split('?')
    try {
      const r = await routesB(pool, { method: 'GET', pathname: `/v1/commercial${pathname}`, search: search ? `?${search}` : '', raw: '', issuer: 'clients-test', actor: 7, capabilities: caps }, new URL(`http://localhost/v1/commercial${path}`))
      return { status: r!.status, body: r!.data as any }
    } catch (e) {
      if (e instanceof CommercialHttpError) return { status: e.status, body: { code: e.code, field: e.field } as any }
      throw e
    }
  }
  const call = (_method: 'GET', path: string) => clients()(path)
  const asDealMaker = clients([...ALL, 'vendor.subscriptions.manage'])
  const tag = `cl${randomUUID().slice(0, 8)}`
  const ids = { activeCustomer: randomUUID(), activeTenant: randomUUID(), bareCustomer: randomUUID(), setupCustomer: randomUUID(), lonelyTenant: randomUUID(), pendingCustomer: randomUUID() }
  async function tenant(id: string, name: string, mode = 'saas') {
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,$2,$3,'dedicated_managed',$4,false)", [id, name, mode, `target-${id}`])
  }
  beforeAll(async () => {
    const { version } = await setup(pool)
    await api('POST', '/catalog/releases', { catalog_version: version, reason: 'clients list fixture' })
    const subscription = randomUUID(), pendingSubscription = randomUUID()
    await tenant(ids.activeTenant, `${tag} active workspace`)
    await tenant(ids.lonelyTenant, `${tag} lonely workspace`, 'non_saas')
    await pool.query('INSERT INTO customers(id,name,tenant_id) VALUES($1,$2,$3)', [ids.activeCustomer, `${tag} active customer`, ids.activeTenant])
    await pool.query('INSERT INTO customers(id,name) VALUES($1,$2)', [ids.bareCustomer, `${tag} bare customer`])
    await pool.query('INSERT INTO customers(id,name,commercial_setup_required) VALUES($1,$2,true)', [ids.setupCustomer, `${tag} setup customer`])
    await pool.query('INSERT INTO customers(id,name) VALUES($1,$2)', [ids.pendingCustomer, `${tag} pending customer`])
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state,renewal_at) VALUES($1,$2,$3,'active','2026-12-01')", [subscription, ids.activeCustomer, ids.activeTenant])
    await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id,agreement_id) VALUES($1,$2,1,$3,$4,$5)', [randomUUID(), subscription, '{}', await seedCharge(pool, subscription), await seedAgreement(pool, subscription)])
    await pool.query('UPDATE subscriptions SET revision=revision+1, applied_revision_id=(SELECT id FROM subscription_revisions WHERE subscription_id=$1) WHERE id=$1', [subscription])
    await pool.query("INSERT INTO subscriptions(id,customer_id,state) VALUES($1,$2,'pending')", [pendingSubscription, ids.pendingCustomer])
    await pool.query('UPDATE customers SET admin_login=$2 WHERE id=$1', [ids.activeCustomer, `Admin.${tag}@Example.test`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$2,$2,false,1)', [ids.activeTenant, `w${tag}`, hostOf()])
  })
  afterAll(async () => { await pool.end() })
  const hostOf = () => `w${tag}.workspaces.example.test`
  const find = (items: any[], name: string) => items.find(item => item.name === `${tag} ${name}`)

  it('lists customers with their workspace and workspaces without a customer', async () => {
    const r = await asDealMaker(`/clients?q=${tag}`)
    expect(r.status).toBe(200)
    expect(r.body.total).toBe(5)
    expect(find(r.body.items, 'active customer')).toMatchObject({
      customer_id: ids.activeCustomer, tenant_id: ids.activeTenant, name: `${tag} active customer`, subscription_state: 'active',
      renewal_at: '2026-12-01', setup_required: false, tenant_status: 'registered',
      apps: [], users: 3, storage_mb: 10240, turn: { stage: 'active', turn: 'system', next: 'none', mine: false },
    })
    // The board's capacity and turn columns exist only for a customer with a deal.
    expect(find(r.body.items, 'bare customer')).toMatchObject({ apps: [], users: null, storage_mb: null, turn: null })
    // A reader of no deals gets the customer, its status and the capacity in force, and no workflow.
    expect(find((await call('GET', `/clients?q=${tag}`)).body.items, 'active customer')).toMatchObject({ subscription_state: 'active', users: 3, turn: null })
    expect(find(r.body.items, 'lonely workspace')).toMatchObject({ customer_id: null, tenant_id: ids.lonelyTenant, subscription_state: null, setup_required: false })
    expect(find(r.body.items, 'bare customer')).toMatchObject({ customer_id: ids.bareCustomer, tenant_id: null, subscription_state: null, tenant_status: null })
    expect(find(r.body.items, 'pending customer')).toMatchObject({ subscription_state: 'awaiting_payment' })
    expect(find(r.body.items, 'setup customer')).toMatchObject({ setup_required: true })
    expect(r.body.items.some((item: any) => item.name === `${tag} active workspace`)).toBe(false)
  })

  it.each([
    ['active', ['active customer']],
    ['awaiting_payment', ['pending customer']],
    ['setup_required', ['bare customer', 'setup customer']],
    ['no_workspace', ['bare customer', 'setup customer', 'pending customer']],
    ['no_commercial', ['lonely workspace']],
  ])('filters by %s', async (state, names) => {
    const r = await call('GET', `/clients?q=${tag}&state=${state}`)
    expect(r.status).toBe(200)
    expect(r.body.items.map((item: any) => item.name.slice(tag.length + 1)).sort()).toEqual([...names].sort())
    expect(r.body.total).toBe(names.length)
  })

  it('finds a customer by its administrator e-mail, its workspace host or an exact customer or workspace id', async () => {
    const names = async (q: string) => (await call('GET', `/clients?q=${encodeURIComponent(q)}`)).body.items.map((item: any) => item.name)
    const active = [`${tag} active customer`]
    expect(await names(`admin.${tag}@example`)).toEqual(active)
    expect(await names(`ADMIN.${tag}`)).toEqual(active)
    expect(await names(`w${tag}.workspaces`)).toEqual(active)
    expect(await names(ids.activeCustomer)).toEqual(active)
    expect(await names(ids.activeTenant)).toEqual(active)
    expect(await names(ids.lonelyTenant)).toEqual([`${tag} lonely workspace`])
    // An id is matched whole: a fragment of it finds nothing.
    expect(await names(ids.activeCustomer.slice(0, 13))).toEqual([])
    // The row never carries the e-mail or the host that matched it.
    const row = (await call('GET', `/clients?q=${encodeURIComponent(`admin.${tag}`)}`)).body.items[0]
    expect(JSON.stringify(row).toLowerCase()).not.toContain('example.test')
  })

  it('pages in stable order and reports the total on an empty page', async () => {
    const all = await call('GET', '/clients')
    expect(all.body.items.length).toBeLessThanOrEqual(25)
    const again = await call('GET', '/clients')
    expect(again.body.items).toEqual(all.body.items)
    const beyond = await call('GET', '/clients?page=9999')
    expect(beyond.body).toMatchObject({ items: [], total: all.body.total })
  })

  it('treats the search text as data and rejects bad input', async () => {
    expect((await call('GET', `/clients?q=${encodeURIComponent("x'; DROP TABLE customers; --")}`)).body).toMatchObject({ items: [], total: 0 })
    expect((await pool.query('SELECT count(*)::int AS n FROM customers')).rows[0].n).toBeGreaterThan(0)
    expect((await call('GET', '/clients?state=bogus')).status).toBe(422)
    expect((await call('GET', '/clients?page=0')).status).toBe(422)
    expect((await call('GET', '/clients?page=x')).status).toBe(422)
  })

  it('requires vendor.read', async () => {
    expect((await clients([])('/clients')).status).toBe(403)
  })
})
