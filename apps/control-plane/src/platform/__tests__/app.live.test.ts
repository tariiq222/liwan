import { actorLabelFor, identityOf, freshUser } from './helpers.js'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomBytes, randomUUID } from 'node:crypto'
import type { Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { Pool } from 'pg'
import { signPlatformRequest } from '@liwan/commercial-contracts/platform/server'
import { migrate } from '../../db.js'
import { createApp } from '../../http.js'
import type { Config } from '../../config.js'
import { url } from '../../__tests__/commercial-helpers.js'
import { requestDeletion } from '../../commercial/tenant-deletion.js'
import { grantPlatformActor } from '../actors.js'
import { platformConfig } from '../config.js'

/** The real server, as the Liwan instance reaches it: HTTP in, the whole routing chain, the control database behind. */
describe.skipIf(!url)('platform API through the control plane server (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  const platform = platformConfig({ PLATFORM_SERVICE_ISSUER: 'liwan-instance-app-test', PLATFORM_SERVICE_KEY: randomBytes(32).toString('hex') })!
  const base: Config = {
    installationId: 'vendor-app-test', key: randomBytes(32).toString('hex'), customerCommercialIssuer: 'customer-app-test', customerCommercialServiceKey: randomBytes(32).toString('hex'),
    inventoryPath: '', repositoryRoot: '', python: 'python3', stateDir: '',
  }
  const servers: Server[] = []
  let withoutPlatform: string
  let withPlatform: string

  async function start(config: Config): Promise<string> {
    const server = createApp(pool, config).listen(0, '127.0.0.1')
    await new Promise<void>(resolve => server.once('listening', resolve))
    servers.push(server)
    return `http://127.0.0.1:${(server.address() as AddressInfo).port}`
  }
  beforeAll(async () => {
    await migrate(pool)
    withoutPlatform = await start(base)
    withPlatform = await start({ ...base, platform })
  })
  afterAll(async () => {
    await Promise.all(servers.map(server => new Promise<void>(resolve => server.close(() => resolve()))))
    await pool.end()
  })

  const reason = 'The customer asked us to keep the workspace'
  type Signing = { key?: string; issuer?: string; nonce?: string; timestamp?: number }
  /** A platform call signed as the Liwan instance signs it, sent over HTTP. */
  function send(origin: string, path: string, actor: number, signing: Signing = {}): Promise<Response> {
    const { headers, body } = signPlatformRequest({ method: 'POST', path, envelope: { actor_user_id: actor, actor_subject: identityOf(actor).subject, input: { reason } },
      issuer: signing.issuer ?? platform.issuer, key: signing.key ?? platform.key, nonce: signing.nonce, timestamp: signing.timestamp })
    return fetch(origin + path, { method: 'POST', headers: { ...headers, 'content-type': 'application/json' }, body })
  }
  const withdrawPath = (customer: string) => `/v1/platform/workspaces/${customer}/deletion/withdraw`

  async function customerAsking(): Promise<string> {
    const customer = randomUUID(), tenant = randomUUID()
    const slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,post_trial_supported,excess_supported) VALUES($1,$2,'saas','shared_managed',$3,true,true,true)", [tenant, 'Platform server test', slug])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, 'Platform server test', tenant, 'Manager', `${customer}@example.test`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.test`, `liwan_scratch_${slug.slice(1)}`])
    await requestDeletion(pool, { customer_id: customer, actor: '7', client_address: '203.0.113.9', secret: 'platform-test-secret-'.repeat(3) })
    return customer
  }
  const requestOf = async (customer: string) => (await pool.query('SELECT state,withdrawn_by,withdrawn_actor,withdraw_reason FROM tenant_deletion_requests WHERE customer_id=$1', [customer])).rows[0]
  const auditResults = async (actor: number) => (await pool.query('SELECT result,status FROM platform_audit_events WHERE actor_user_id=$1 ORDER BY created_at', [actor])).rows

  it('answers 404, not 401, to the whole namespace while no platform identity is configured', async () => {
    const customer = await customerAsking()
    const answer = await send(withoutPlatform, withdrawPath(customer), freshUser())
    expect(answer.status).toBe(404)
    expect(await answer.json()).toEqual({ code: 'not_found', message: 'Endpoint not found' })
    expect((await requestOf(customer)).state).toBe('requested')
  })

  it('refuses an actor without the grant, then withdraws once granted, and refuses the identical replay', async () => {
    const customer = await customerAsking()
    const actor = freshUser()
    const path = withdrawPath(customer)
    expect((await send(withPlatform, path, actor)).status).toBe(403)
    expect(await auditResults(actor)).toEqual([{ result: 'refused', status: 403 }])
    expect((await requestOf(customer)).state).toBe('requested')

    await grantPlatformActor(pool, { ...identityOf(actor, platform.issuer), capability: 'workspaces.deletion.withdraw', by: 'test:operator', reason: 'Server test grant' })
    const signing = { nonce: randomBytes(16).toString('hex'), timestamp: Math.floor(Date.now() / 1000) }
    const done = await send(withPlatform, path, actor, signing)
    expect(done.status).toBe(200)
    expect(await requestOf(customer)).toEqual({ state: 'withdrawn', withdrawn_by: 'vendor', withdrawn_actor: (await actorLabelFor(pool, actor, 'workspaces.deletion.withdraw', false, platform.issuer)), withdraw_reason: reason })
    expect((await send(withPlatform, path, actor, signing)).status).toBe(401)
    expect(await auditResults(actor)).toEqual([{ result: 'refused', status: 403 }, { result: 'authorized', status: null }, { result: 'succeeded', status: 200 }])
  })

  it('refuses a bad signature the same way for a known and an unknown actor, and writes nothing for it', async () => {
    const customer = await customerAsking()
    const known = freshUser(), unknown = freshUser()
    await grantPlatformActor(pool, { ...identityOf(known, platform.issuer), capability: 'workspaces.deletion.withdraw', by: 'test:operator', reason: 'Server test grant' })
    const wrongKey = { key: randomBytes(32).toString('hex') }
    const first = await send(withPlatform, withdrawPath(customer), known, wrongKey)
    const second = await send(withPlatform, withdrawPath(customer), unknown, wrongKey)
    expect([first.status, await first.text()]).toEqual([second.status, await second.text()])
    expect(first.status).toBe(401)
    expect(await auditResults(known)).toEqual([])
    expect(await auditResults(unknown)).toEqual([])
  })

  it('refuses the customer web tier\'s key and issuer on the platform namespace', async () => {
    const customer = await customerAsking()
    const actor = freshUser()
    await grantPlatformActor(pool, { ...identityOf(actor, platform.issuer), capability: 'workspaces.deletion.withdraw', by: 'test:operator', reason: 'Server test grant' })
    const path = withdrawPath(customer)
    expect((await send(withPlatform, path, actor, { key: base.customerCommercialServiceKey, issuer: base.customerCommercialIssuer })).status).toBe(401)
    expect((await send(withPlatform, path, actor, { key: base.customerCommercialServiceKey })).status).toBe(401)
    expect((await send(withPlatform, path, actor, { issuer: base.customerCommercialIssuer })).status).toBe(401)
    expect((await requestOf(customer)).state).toBe('requested')
  })

  it('does not let a platform signature open a customer route', async () => {
    const actor = freshUser()
    for (const path of ['/v1/customer/subscription', '/v1/customer/subscription/cancel']) {
      expect((await send(withPlatform, path, actor)).status, path).toBe(401)
    }
  })

  it('leaves /v1/platform/ai-provider to the vendor admin login: 401, never the platform 404 or signature path', async () => {
    const nonces = async () => Number((await pool.query('SELECT count(*) FROM service_nonces WHERE issuer=$1', [platform.issuer])).rows[0].count)
    const before = await nonces()
    for (const path of ['/v1/platform/ai-provider/presets', '/v1/platform/ai-provider']) {
      const answer = await fetch(withPlatform + path)
      expect(answer.status, path).toBe(401)
      expect((await answer.json() as { code: string }).code, path).not.toBe('not_found')
    }
    expect(await nonces()).toBe(before)
  })

  it('has no route that starts or confirms a deletion or restores a workspace', async () => {
    const customer = await customerAsking()
    const actor = freshUser()
    await grantPlatformActor(pool, { ...identityOf(actor, platform.issuer), capability: 'workspaces.deletion.withdraw', by: 'test:operator', reason: 'Server test grant' })
    for (const tail of ['deletion/request', 'deletion/confirm', 'deletion', 'restore', 'deletion/restore']) {
      expect((await send(withPlatform, `/v1/platform/workspaces/${customer}/${tail}`, actor)).status, tail).toBe(404)
    }
    expect((await requestOf(customer)).state).toBe('requested')
  })
})
