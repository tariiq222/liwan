import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { changeAdminLogin } from '../commercial/admin-login.js'
import { invitationVendorHttp } from '../commercial/invitation-http.js'
import { onSubscriptionActivated, withTenantInvitationLock } from '../commercial/invitations.js'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { migrate } from '../db.js'
import { url } from './commercial-helpers.js'

describe.skipIf(!url)('issuing an invitation: the vendor resend and the first issue (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  /** A workspace billing feeds. `applied` delivers its first revision the way a receipt leaves it: an applied release, then the subscription's applied revision. */
  async function workspace({ hosting = 'shared_managed', applied = true, address = `manager-${randomUUID()}@example.test` as string | null } = {}) {
    const customer = randomUUID(), tenant = randomUUID(), subscription = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Resend','saas',$2,$3,true)", [tenant, hosting, `t${tenant.replaceAll('-', '')}`])
    await pool.query("INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,'Resend customer',$2,$3)", [customer, tenant, address])
    await pool.query("INSERT INTO subscriptions(id,customer_id,tenant_id,state) VALUES($1,$2,$3,'active')", [subscription, customer, tenant])
    if (applied) {
      const revision = randomUUID(), entitlement = { modules: [], features: {}, digest: 'd'.repeat(64), compiler_version: 1 }
      await pool.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,quote_id) VALUES($1,$2,1,$3,$4)', [revision, subscription, { entitlement }, randomUUID()])
      await pool.query("INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized,applied_at) VALUES($1,$2,'billing',$3,$4,true,now())", [randomUUID(), tenant, revision, entitlement])
      await pool.query('UPDATE subscriptions SET applied_revision_id=$2,revision=revision+1 WHERE id=$1', [subscription, revision])
    }
    return { customer, tenant, subscription, address }
  }
  const accepted = (customer: string, tenant: string, address: string) => pool.query(
    "INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,consumed_at) VALUES($1,$2,$3,$4,$5,now()+interval '1 day',now())", [randomUUID(), customer, tenant, address, randomUUID()])

  const resend = async (customer: string, body: Record<string, unknown> = {}, over: Record<string, unknown> = {}) => {
    try {
      const answer = await invitationVendorHttp(pool, { method: 'POST', pathname: `/v1/commercial/customers/${customer}/invitations`, raw: JSON.stringify(body), actor: 7, issuer: vendorActorIssuer('resend-test'),
        capabilities: ['vendor.subscriptions.manage'], stepUpFresh: true, ...over } as never)
      return { status: answer!.status, data: answer!.data as Record<string, any> }
    } catch (error) {
      if (error instanceof CommercialHttpError) return { status: error.status, data: { code: error.code, field: error.field } as Record<string, any> }
      throw error
    }
  }
  const live = async (customer: string) => (await pool.query('SELECT id,admin_login FROM admin_invitations WHERE customer_id=$1 AND consumed_at IS NULL AND revoked_at IS NULL', [customer])).rows
  const audits = async (customer: string) => (await pool.query("SELECT actor,subject,reason,metadata FROM audit_events WHERE action='invitation.reissued' AND metadata->>'customer_id'=$1", [customer])).rows

  it('queues a new link and revokes the earlier one', async () => {
    const { customer, tenant, address } = await workspace()
    const first = await resend(customer)
    expect(first).toEqual({ status: 202, data: { id: expect.any(String), expires_at: expect.any(String), delivery_status: 'queued' } })
    const hours = (Date.parse(first.data.expires_at) - Date.now()) / 3_600_000
    expect(hours).toBeGreaterThan(71)
    expect(hours).toBeLessThanOrEqual(72)
    const second = await resend(customer, { ttl_seconds: 300 })
    expect(Date.parse(second.data.expires_at) - Date.now()).toBeLessThanOrEqual(300_000)
    expect(await live(customer)).toEqual([{ id: second.data.id, admin_login: address }])
    expect(await audits(customer)).toContainEqual({ actor: 'account:7', subject: second.data.id, reason: 'Vendor resent the invitation',
      metadata: { source: 'vendor', tenant_id: tenant, customer_id: customer, expires_at: second.data.expires_at } })
  })

  it('refuses without the capability, a fresh step-up or a valid body, and a workspace that cannot take one, issuing nothing', async () => {
    const ready = await workspace(), waiting = await workspace({ applied: false }), nobody = await workspace({ address: null }), active = await workspace(), dedicated = await workspace({ hosting: 'dedicated_managed' })
    await accepted(active.customer, active.tenant, active.address!)
    expect(await resend(ready.customer, {}, { capabilities: ['vendor.read'] })).toMatchObject({ status: 403, data: { code: 'forbidden' } })
    expect(await resend(ready.customer, {}, { stepUpFresh: false })).toMatchObject({ status: 403, data: { code: 'step_up_required' } })
    expect(await resend(ready.customer, { ttl_seconds: 10 })).toMatchObject({ status: 422 })
    expect(await resend(randomUUID())).toMatchObject({ status: 404, data: { code: 'not_found' } })
    expect(await resend(waiting.customer)).toMatchObject({ status: 409, data: { code: 'not_ready' } })
    expect(await resend(nobody.customer)).toMatchObject({ status: 422, data: { code: 'invalid', field: 'admin_login' } })
    expect(await resend(active.customer)).toMatchObject({ status: 409, data: { code: 'invitation_accepted' } })
    expect(await resend(dedicated.customer)).toMatchObject({ status: 409, data: { code: 'tenant_hosted_elsewhere' } })
    for (const { customer } of [ready, waiting, nobody, active, dedicated]) {
      expect(await live(customer)).toEqual([])
      expect(await audits(customer)).toEqual([])
    }
  })

  /** Changes the address and starts `issue` while that change waits, uncommitted, for the tenant lock: an address read outside the lock is still the old one. */
  async function issueDuringChange<T>({ customer, tenant }: { customer: string; tenant: string }, next: string, issue: () => Promise<T>): Promise<T> {
    let holderPid = 0, release = () => {}
    const released = new Promise<void>(resolve => { release = () => resolve() })
    const holder = withTenantInvitationLock(pool, tenant, async c => { holderPid = (await c.query('SELECT pg_backend_pid() AS pid')).rows[0].pid; await released })
    /** Until `count` sessions queue behind the held tenant lock; PostgreSQL grants it in the order they asked. */
    const queued = (count: number) => vi.waitFor(async () => {
      expect(holderPid).toBeGreaterThan(0)
      expect((await pool.query('SELECT count(*)::int AS n FROM pg_stat_activity WHERE $1::int = ANY(pg_blocking_pids(pid))', [holderPid])).rows[0].n).toBe(count)
    }, { timeout: 4000, interval: 20 })
    const calls: Promise<unknown>[] = [holder]
    try {
      await queued(0)
      calls.push(changeAdminLogin(pool, { customer_id: customer, admin_login: next, reason: 'The manager left', actor: 'test:operator', client_address: null }))
      await queued(1)
      calls.push(issue())
      await queued(2)
    } finally { release() }
    const [, changed, issued] = await Promise.all(calls)
    expect(changed).toMatchObject({ admin_login: next })
    return issued as T
  }

  // In both, a manager activated the workspace under an earlier address, so the address may change and the one on record was never accepted.
  it('a resend that starts while the address is being changed invites the new address, never the old one', async () => {
    const f = await workspace()
    await accepted(f.customer, f.tenant, `first-${f.customer}@example.test`)
    expect(await resend(f.customer)).toMatchObject({ status: 202 })
    expect(await live(f.customer)).toMatchObject([{ admin_login: f.address }])
    const next = `next-${f.customer}@example.test`
    const resent = await issueDuringChange(f, next, () => resend(f.customer))
    expect(resent).toMatchObject({ status: 202 })
    expect(await live(f.customer)).toEqual([{ id: resent.data.id, admin_login: next }])
  })

  it('a first issue that starts while the address is being changed invites the new address, never the old one', async () => {
    const f = await workspace()
    await accepted(f.customer, f.tenant, `first-${f.customer}@example.test`)
    const next = `next-${f.customer}@example.test`
    const id = await issueDuringChange(f, next, () => onSubscriptionActivated(pool, f.subscription))
    expect(await live(f.customer)).toEqual([{ id, admin_login: next }])
  })
})
