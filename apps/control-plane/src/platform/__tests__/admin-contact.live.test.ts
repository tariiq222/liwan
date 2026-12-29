import { actorLabelFor, identityOf, freshUser } from './helpers.js'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { PLATFORM_CAPABILITIES } from '@liwan/commercial-contracts/platform'
import { ADMIN_LOGIN_NOTICE_KIND } from '../../commercial/admin-login.js'
import { requestDeletion } from '../../commercial/tenant-deletion.js'
import { migrate, transaction } from '../../db.js'
import { declareWriter } from '../../entitlements/source.js'
import { url } from '../../__tests__/commercial-helpers.js'
import { grantPlatformActor } from '../actors.js'
import { ADMIN_CONTACT_ROUTES } from '../admin-contact.js'
import { askAs, auditRows, expectInvalidInput, grantedActor } from '../read/__tests__/workspace-fixtures.js'
import { probeReadOnly } from '../read/__tests__/read-only-pool.js'

const CAPABILITY = 'workspaces.admin_contact.manage'
const reason = 'The first manager left the company'
type Source = 'billing_source' | 'manual'
type Fixture = { source?: Source; hosting?: string; applied?: boolean; activated?: boolean; address?: string | null }

describe.skipIf(!url)('platform admin contact (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  const freshAddress = (label = 'manager') => `${label}-${randomUUID()}@example.test`
  async function insertCustomer(tenant: string | null, address: string | null) {
    const customer = randomUUID()
    await pool.query("INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,'Admin contact customer',$2,$3)", [customer, tenant, address])
    return customer
  }
  const insertInvitation = (customer: string, tenant: string, address: string, consumed: boolean) => pool.query(
    "INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,consumed_at) VALUES($1,$2,$3,$4,$5,now()+interval '1 day',CASE WHEN $6::boolean THEN now() END)",
    [randomUUID(), customer, tenant, address, randomUUID(), consumed])
  /** A workspace a source other than billing feeds: it has no subscription. `activated` means its manager accepted an invitation. */
  async function workspace({ source = 'manual', hosting = 'shared_managed', applied = true, activated = false, address = freshAddress() }: Fixture = {}) {
    const tenant = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Admin contact','saas',$2,$3,true)", [tenant, hosting, `t${tenant.replaceAll('-', '')}`])
    const customer = await insertCustomer(tenant, address)
    await transaction(pool, async client => {
      await declareWriter(client, source)
      await client.query('INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,$2)', [tenant, source])
      if (!applied) return
      const release = randomUUID()
      await client.query('INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized,applied_at) VALUES($1,$2,$3,$4,$5,true,now())',
        [release, tenant, source, randomUUID(), { modules: [], features: {}, digest: 'd'.repeat(64), compiler_version: 1 }])
      await client.query('UPDATE entitlement_state SET applied_release_id=$2 WHERE control_tenant_id=$1', [tenant, release])
    })
    if (activated) await insertInvitation(customer, tenant, address!, true)
    return { customer, tenant, address }
  }
  const retire = (customer: string) => pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
    VALUES($1,$2,'deleting',now(),'t',now(),'t',now(),now(),now(),now(),'{}'::jsonb,$3,'not_cancellable','no_subscription')`, [randomUUID(), customer, 'a'.repeat(64)])

  const path = (customer: string, tail: string) => `/v1/platform/workspaces/${customer}/${tail}`
  const preview = (actor: number, customer: string, admin_login: string) => askAs(pool, actor, path(customer, 'admin-login/preview'), { admin_login })
  const change = (actor: number, customer: string, admin_login: string) => askAs(pool, actor, path(customer, 'admin-login/change'), { admin_login, reason })
  const resend = (actor: number, customer: string) => askAs(pool, actor, path(customer, 'invitation/resend'), { reason })
  const refusal = (status: number, code: string, field?: string) => ({ status, data: { code, message: code, ...(field ? { field } : {}) } })
  const live = async (customer: string) => (await pool.query('SELECT id,admin_login FROM admin_invitations WHERE customer_id=$1 AND consumed_at IS NULL AND revoked_at IS NULL', [customer])).rows
  const calls = (route: string, target: string, result: string, status: number, code: string | null) => {
    const row = { capability: CAPABILITY, method: 'POST', route, target }
    return [{ ...row, result: 'authorized', status: null, code: null }, { ...row, result, status, code }]
  }
  /** Everything the three routes could write for the customer outside the platform audit. */
  const written = async (customer: string) => JSON.stringify(await Promise.all([
    'SELECT * FROM customers WHERE id=$1',
    'SELECT * FROM admin_invitations WHERE customer_id=$1 ORDER BY created_at,id',
    'SELECT * FROM tenant_deletion_requests WHERE customer_id=$1 ORDER BY id',
    "SELECT * FROM audit_events WHERE subject=$1 OR metadata->>'customer_id'=$1 ORDER BY created_at,id",
    'SELECT * FROM commercial_outbox WHERE aggregate_id IN (SELECT id::text FROM admin_invitations WHERE customer_id=$1::uuid) OR aggregate_id=$1::text ORDER BY id',
  ].map(async sql => (await pool.query(sql, [customer])).rows)))

  it.each([
    ['admin-login/preview', 'workspaces.admin_login.preview', { admin_login: 'new@example.test' }],
    ['admin-login/change', 'workspaces.admin_login.change', { admin_login: 'new@example.test', reason }],
    ['invitation/resend', 'workspaces.invitation.resend', { reason }],
  ])('%s is refused to an actor holding every other capability, with an audit row and nothing written', async (tail, route, input) => {
    const { customer } = await workspace({ activated: tail !== 'invitation/resend' })
    const actor = freshUser()
    for (const capability of PLATFORM_CAPABILITIES) if (capability !== CAPABILITY) await grantPlatformActor(pool, { ...identityOf(actor), capability, by: 'test:operator', reason: 'Live test grant' })
    const before = await written(customer)
    expect(await askAs(pool, actor, path(customer, tail), input)).toEqual({ status: 403, data: { code: 'forbidden', message: 'Forbidden' } })
    expect(await auditRows(pool, actor)).toEqual([{ capability: CAPABILITY, method: 'POST', route, target: customer, result: 'refused', status: 403, code: 'forbidden' }])
    expect(await written(customer)).toBe(before)
  })

  it('refuses an address, a reason or a field the contract does not take', async () => {
    const { customer } = await workspace({ activated: true })
    const actor = await grantedActor(pool, CAPABILITY)
    const before = await written(customer)
    await expectInvalidInput(pool, actor, path(customer, 'admin-login/preview'), { admin_login: 'not an address' })
    await expectInvalidInput(pool, actor, path(customer, 'admin-login/change'), { admin_login: 'new@example.test' })
    await expectInvalidInput(pool, actor, path(customer, 'invitation/resend'), { reason, admin_login: 'new@example.test' })
    expect(await written(customer)).toBe(before)
  })

  it('previews how many other customers hold the address and writes nothing but the platform audit', async () => {
    const { customer } = await workspace({ activated: true })
    const actor = await grantedActor(pool, CAPABILITY)
    const shared = freshAddress('shared')
    for (const address of [shared, shared.toUpperCase()]) await insertCustomer(null, address)
    const before = await written(customer)
    expect(await preview(actor, customer, shared)).toEqual({ status: 200, data: { other_customers_with_address: 2 } })
    expect(await auditRows(pool, actor)).toEqual(calls('workspaces.admin_login.preview', customer, 'succeeded', 200, null))
    expect(await preview(actor, customer, freshAddress('free'))).toEqual({ status: 200, data: { other_customers_with_address: 0 } })
    expect(await written(customer)).toBe(before)
    const route = ADMIN_CONTACT_ROUTES.find(candidate => candidate.name === 'workspaces.admin_login.preview')!
    expect(await probeReadOnly(route, pool, path(customer, 'admin-login/preview'), { admin_login: shared })).toMatchObject({ violations: [], answer: { status: 200 } })
  })

  it('changes the address as the Liwan user: both addresses are told, the deletion code is killed and unused links are revoked', async () => {
    const { customer, tenant, address: old } = await workspace({ activated: true })
    await insertInvitation(customer, tenant, old!, false)
    await requestDeletion(pool, { actor: '9', client_address: '203.0.113.9', customer_id: customer, secret: 'admin-contact-secret-'.repeat(3) })
    const actor = await grantedActor(pool, CAPABILITY)
    const next = freshAddress('next')
    expect(await change(actor, customer, next)).toEqual({ status: 200, data: { admin_login: next, previous_admin_login: old, deletion_code_invalidated: true } })
    expect(await auditRows(pool, actor)).toEqual(calls('workspaces.admin_login.change', customer, 'succeeded', 200, null))
    expect((await pool.query('SELECT admin_login FROM customers WHERE id=$1', [customer])).rows).toEqual([{ admin_login: next }])
    expect(await live(customer)).toEqual([])
    expect((await pool.query('SELECT state,code_hash FROM tenant_deletion_requests WHERE customer_id=$1', [customer])).rows).toEqual([{ state: 'requested', code_hash: null }])
    const notices = (await pool.query('SELECT status,payload FROM commercial_outbox WHERE kind=$1 AND aggregate_id=$2', [ADMIN_LOGIN_NOTICE_KIND, customer])).rows
    expect(notices.map(notice => [notice.payload.role, notice.payload.to, notice.status]).sort()).toEqual([['new', next, 'pending'], ['previous', old, 'pending']])
    const audits = (await pool.query("SELECT action,actor,reason,metadata FROM audit_events WHERE subject=$1 AND action IN ('customer.admin_login_changed','tenant_deletion.code_invalidated') ORDER BY action", [customer])).rows
    expect(audits).toEqual([
      { action: 'customer.admin_login_changed', actor: (await actorLabelFor(pool, actor, 'workspaces.admin_contact.manage', false)), reason, metadata: { previous_admin_login: old, admin_login: next, tenant_id: tenant, deletion_code_invalidated: true, client_address: null } },
      { action: 'tenant_deletion.code_invalidated', actor: (await actorLabelFor(pool, actor, 'workspaces.admin_contact.manage', false)), reason, metadata: expect.anything() },
    ])
    expect(await change(actor, customer, next)).toEqual(refusal(409, 'admin_login_unchanged'))
  })

  it('preview and change refuse an unknown customer, one without a workspace, a workspace nobody activated and one being deleted', async () => {
    const actor = await grantedActor(pool, CAPABILITY)
    const waiting = await workspace()
    await insertInvitation(waiting.customer, waiting.tenant, waiting.address!, false)
    const prospect = await insertCustomer(null, freshAddress('prospect'))
    const retiring = (await workspace({ activated: true })).customer
    await retire(retiring)
    for (const [customer, expected] of [[randomUUID(), refusal(404, 'not_found')], [prospect, refusal(409, 'no_workspace')], [waiting.customer, refusal(409, 'workspace_not_activated')], [retiring, refusal(409, 'tenant_retiring')]] as const) {
      const before = await written(customer)
      expect(await preview(actor, customer, 'new@example.test')).toEqual(expected)
      expect(await change(actor, customer, 'new@example.test')).toEqual(expected)
      expect(await written(customer)).toBe(before)
    }
  })

  it.each(['billing_source', 'manual'] as const)('resends the invitation of a workspace %s feeds, which has no subscription', async source => {
    const { customer, tenant, address } = await workspace({ source })
    await insertInvitation(customer, tenant, address!, false)
    const actor = await grantedActor(pool, CAPABILITY)
    const answer = await resend(actor, customer)
    expect(answer).toEqual({ status: 202, data: { invitation_id: expect.any(String), expires_at: expect.any(String), delivery_status: 'queued' } })
    const { invitation_id, expires_at } = answer.data as { invitation_id: string; expires_at: string }
    expect(await auditRows(pool, actor)).toEqual(calls('workspaces.invitation.resend', customer, 'succeeded', 202, null))
    expect(await live(customer)).toEqual([{ id: invitation_id, admin_login: address }])
    expect((await pool.query("SELECT status FROM commercial_outbox WHERE kind='invitation.send' AND aggregate_id=$1", [invitation_id])).rows).toEqual([{ status: 'pending' }])
    expect((await pool.query('SELECT actor,action,reason,metadata FROM audit_events WHERE subject=$1', [invitation_id])).rows).toEqual([
      { actor: (await actorLabelFor(pool, actor, 'workspaces.admin_contact.manage', false)), action: 'invitation.reissued', reason, metadata: { source: 'platform', tenant_id: tenant, customer_id: customer, expires_at } }])
  })

  it('the resend names why it cannot invite, and issues nothing', async () => {
    const actor = await grantedActor(pool, CAPABILITY)
    const retiring = (await workspace()).customer
    await retire(retiring)
    const cases: [string, ReturnType<typeof refusal>][] = [
      [randomUUID(), refusal(404, 'not_found')],
      [retiring, refusal(409, 'tenant_retiring')],
      [await insertCustomer(null, freshAddress('prospect')), refusal(409, 'not_ready')],
      [(await workspace({ applied: false })).customer, refusal(409, 'not_ready')],
      [(await workspace({ address: null })).customer, refusal(422, 'invalid', 'admin_login')],
      [(await workspace({ activated: true })).customer, refusal(409, 'invitation_accepted')],
      [(await workspace({ hosting: 'dedicated_managed' })).customer, refusal(409, 'tenant_hosted_elsewhere')],
      [(await workspace({ hosting: 'customer_hosted' })).customer, refusal(409, 'tenant_hosted_elsewhere')],
    ]
    for (const [customer, expected] of cases) {
      const before = await written(customer)
      expect(await resend(actor, customer)).toEqual(expected)
      expect(await written(customer)).toBe(before)
    }
  })
})
