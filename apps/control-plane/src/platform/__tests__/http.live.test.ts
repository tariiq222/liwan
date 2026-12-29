import { actorLabelFor, identityOf, call, freshUser, signed, spyOn, withdrawPath } from './helpers.js'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate } from '../../db.js'
import { url } from '../../__tests__/commercial-helpers.js'
import { requestDeletion } from '../../commercial/tenant-deletion.js'
import { grantPlatformActor, revokePlatformActor } from '../actors.js'

describe.skipIf(!url)('platform API against the control database (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  const reason = 'The customer asked us to keep the workspace'

  /** A customer with a workspace and an open deletion request, made the way the customer's own route makes it. */
  async function customerAsking() {
    const customer = randomUUID(), tenant = randomUUID()
    const slug = `t${tenant.replaceAll('-', '')}`
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,post_trial_supported,excess_supported) VALUES($1,$2,'saas','shared_managed',$3,true,true,true)", [tenant, 'Platform withdrawal', slug])
    await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,$2,$3,$4,$5)', [customer, 'Platform withdrawal', tenant, 'Manager', `${customer}@example.test`])
    await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, `${slug}.test`, `liwan_scratch_${slug.slice(1)}`])
    await requestDeletion(pool, { customer_id: customer, actor: '7', client_address: '203.0.113.9', secret: 'platform-test-secret-'.repeat(3) })
    return customer
  }
  const granted = async (capability: 'workspaces.deletion.withdraw' | 'audit.read' = 'workspaces.deletion.withdraw') => {
    const user = freshUser()
    await grantPlatformActor(pool, { ...identityOf(user), capability, by: 'test:operator', reason: 'Live test grant' })
    return user
  }
  const platformRows = async (actor: number) => (await pool.query('SELECT capability,method,route,target,result,status,code FROM platform_audit_events WHERE actor_user_id=$1 ORDER BY created_at', [actor])).rows
  const row = (target: string, result: string, status: number | null, code: string | null) => ({ capability: 'workspaces.deletion.withdraw', method: 'POST', route: 'workspaces.deletion.withdraw', target, result, status, code })
  const requestOf = async (customer: string) => (await pool.query('SELECT state,withdrawn_by,withdrawn_actor,withdraw_reason FROM tenant_deletion_requests WHERE customer_id=$1', [customer])).rows[0]

  it('withdraws a customer\'s request for a granted actor and records who, why and where', async () => {
    const customer = await customerAsking()
    const actor = await granted()
    const answer = await call(pool, signed({ path: withdrawPath(customer), actor, input: { reason } }))
    expect(answer).toMatchObject({ status: 200, data: { deletion: { customer_id: customer, state: 'withdrawn', withdrawn_by: 'vendor', withdraw_reason: reason } } })
    expect(await requestOf(customer)).toEqual({ state: 'withdrawn', withdrawn_by: 'vendor', withdrawn_actor: (await actorLabelFor(pool, actor, 'workspaces.deletion.withdraw', false)), withdraw_reason: reason })
    const audits = (await pool.query("SELECT actor,reason FROM audit_events WHERE subject=$1 AND action='tenant_deletion.withdrawn'", [customer])).rows
    expect(audits).toEqual([{ actor: (await actorLabelFor(pool, actor, 'workspaces.deletion.withdraw', false)), reason }])
    expect(await platformRows(actor)).toEqual([row(customer, 'authorized', null, null), row(customer, 'succeeded', 200, null)])
  })

  it('refuses an actor who was never granted, one whose grant was revoked and one granted another capability, each with 403 and an audit row', async () => {
    const customer = await customerAsking()
    const never = freshUser()
    const revoked = await granted()
    await revokePlatformActor(pool, { ...identityOf(revoked), capability: 'workspaces.deletion.withdraw', by: 'test:operator', reason: 'Live test revoke' })
    const other = await granted('audit.read')
    const answers = []
    for (const actor of [never, revoked, other]) {
      answers.push(await call(pool, signed({ path: withdrawPath(customer), actor, input: { reason } })))
      expect(await platformRows(actor)).toEqual([row(customer, 'refused', 403, 'forbidden')])
    }
    expect(new Set(answers.map(answer => JSON.stringify(answer))).size).toBe(1)
    expect(answers[0]).toEqual({ status: 403, data: { code: 'forbidden', message: 'Forbidden' } })
    expect((await requestOf(customer)).state).toBe('requested')
  })

  it('refuses a missing or short reason with 422 and an audit row, and leaves the request open', async () => {
    const customer = await customerAsking()
    const actor = await granted()
    expect((await call(pool, signed({ path: withdrawPath(customer), actor, input: {} })))?.status).toBe(422)
    expect((await call(pool, signed({ path: withdrawPath(customer), actor, input: { reason: 'no' } })))?.status).toBe(422)
    expect((await platformRows(actor)).map(r => [r.result, r.status, r.code, r.target])).toEqual(Array(2).fill(['refused', 422, 'invalid', customer]))
    expect((await requestOf(customer)).state).toBe('requested')
  })

  it('answers 404 for an unknown customer or a path segment that is not an id, only after the capability check, and audits both', async () => {
    const actor = await granted()
    const unknown = randomUUID()
    expect(await call(pool, signed({ path: withdrawPath(unknown), actor, input: { reason } }))).toEqual({ status: 404, data: { code: 'not_found', message: 'not_found' } })
    expect((await call(pool, signed({ path: withdrawPath('not-an-id'), actor, input: { reason } })))?.status).toBe(404)
    expect(await platformRows(actor)).toEqual([row(unknown, 'authorized', null, null), row(unknown, 'refused', 404, 'not_found'), row('not-an-id', 'authorized', null, null), row('not-an-id', 'refused', 404, 'not_found')])
    expect((await call(pool, signed({ path: withdrawPath(unknown), actor: freshUser(), input: { reason } })))?.status).toBe(403)
  })

  it('reads no actor and writes no audit row for a bad signature or a replay, and refuses the replay of a call that succeeded', async () => {
    const customer = await customerAsking()
    const actor = await granted()
    const spy = spyOn(pool)
    const tampered = { ...signed({ path: withdrawPath(customer), actor, input: { reason } }), raw: JSON.stringify({ actor_user_id: actor, input: { reason: 'A different reason' } }) }
    expect((await call(spy.pool, tampered))?.status).toBe(401)
    expect(spy.sql.filter(text => /platform_actors|platform_audit_events/.test(text))).toEqual([])
    expect(await platformRows(actor)).toEqual([])
    const request = signed({ path: withdrawPath(customer), actor, input: { reason } })
    expect((await call(spy.pool, request))?.status).toBe(200)
    expect(await call(spy.pool, request)).toEqual({ status: 401, data: { code: 'unauthorized', message: 'Unauthorized' } })
    expect(await platformRows(actor)).toHaveLength(2)
  })
})
