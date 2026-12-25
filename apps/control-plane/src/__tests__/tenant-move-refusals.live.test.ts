// Real PostgreSQL: what the control plane still accepts for a workspace that was adopted here (`tenant-adopt`) or handed over to its own host
// (`tenant-hosting --to dedicated`), and for one whose hand-over is not committed yet. Gated on CONTROL_TEST_DATABASE_URL.
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { createHash, randomUUID } from 'node:crypto'
import { mkdtemp, realpath, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Pool } from 'pg'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { invitationVendorHttp } from '../commercial/invitation-http.js'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { routesB } from '../commercial/routes-b.js'
import { requestDeletion } from '../commercial/tenant-deletion.js'
import { createPool, migrate } from '../db.js'
import { createApp } from '../http.js'
import { askAs, grantedActor } from '../platform/read/__tests__/workspace-fixtures.js'
import { listSharedBackups } from '../shared/backup-list.js'
import { requestRestorePublication } from '../shared/restore-publication.js'
import type { SharedRuntimeConfig } from '../shared/runtime-config.js'
import { adoptTenant, changeHosting, exportLine, type Hosting, type TenantExport } from '../shared/tenant-move.js'
import { discoverTenantStorage, requestTenantStorage } from '../shared/tenant-storage.js'
import { url } from './commercial-helpers.js'
import { heldAt, waitsForLock } from './helpers/lock-race.js'
import { TEST_KEY, vendorSession } from './helpers/vendor-session.js'

vi.setConfig({ testTimeout: 60_000 })

const who = { operator: 'cli:alice', reason: 'Move to its own host', dryRun: false }
const reason = 'Asked by the support desk'
const issuer = 'move-refusals-test'
const hex = () => randomUUID().replaceAll('-', '')

type Workspace = { id: string; slug: string; host: string; database: string }

describe.skipIf(!url)('a moved or adopted workspace (live PostgreSQL)', () => {
  const name = `liwan_control_scratch_refusals${hex().slice(0, 8)}`
  let pool: Pool, root = '', registry = '', origin = ''
  let server: ReturnType<ReturnType<typeof createApp>['listen']>
  let vendor: Awaited<ReturnType<typeof vendorSession>>
  const actor = () => ({ issuer: vendorActorIssuer(issuer), actorUid: vendor.accountId })

  const databaseUrl = (database: string) => { const u = new URL(url!); u.pathname = `/${database}`; return u.toString() }
  async function onServer(sql: string) {
    const admin = new Pool({ connectionString: databaseUrl('postgres'), max: 1 })
    try { await admin.query(sql) } finally { await admin.end() }
  }

  beforeAll(async () => {
    await onServer(`CREATE DATABASE ${name}`)
    pool = createPool(databaseUrl(name), { max: 8 })
    await migrate(pool, { allowEmptyDatabase: true })
    root = await realpath(await mkdtemp(join(tmpdir(), 'liwan-move-refusals-')))
    registry = join(root, 'registry.json')
    vendor = await vendorSession(pool, issuer, ['sales_manager', 'operations'])
    // The registry never publishes empty: this workspace stays when another is handed over.
    await adopted()
    server = createApp(pool, { installationId: issuer, key: TEST_KEY, inventoryPath: '', repositoryRoot: '/nonexistent', python: 'python3', stateDir: '/nonexistent-state' }).listen(0, '127.0.0.1')
    await new Promise<void>(resolve => server.once('listening', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('missing address')
    origin = `http://127.0.0.1:${address.port}`
  })
  afterAll(async () => {
    if (server) await new Promise<void>(resolve => server.close(() => resolve()))
    await pool?.end()
    await onServer(`DROP DATABASE IF EXISTS ${name}`)
    if (root) await rm(root, { recursive: true, force: true })
  })

  /** A workspace the real command adopted: no customer, onboarding or storage row, and in the state a workspace must be in to be handed over. */
  async function adopted(): Promise<Workspace> {
    const w = { id: randomUUID(), slug: `t${hex()}`, host: `w${hex().slice(0, 12)}.move.test`, database: `liwan_scratch_${hex()}` }
    const exported: TenantExport = {
      format: 'liwan-tenant-move', version: 1, tenant: { id: w.id, name: 'Moved workspace' }, binding: { tenant_id: w.slug, host: w.host, database: w.database },
      release: { id: randomUUID(), revision_id: randomUUID(), entitlement: { modules: ['liwan_core'], features: { 'users.limit': 3 }, digest: 'a'.repeat(64), compiler_version: '1' } },
      coverage_revision: 1,
    }
    expect(await adoptTenant(pool, registry, { ...who, exported, sha256: createHash('sha256').update(`${exportLine(exported)}\n`).digest('hex') })).toBe('moved')
    return w
  }
  const move = (w: Workspace, to: Hosting) => changeHosting(pool, registry, { ...who, tenantId: w.id, to })
  async function customerOf(tenant: string) {
    const customer = randomUUID()
    await pool.query("INSERT INTO customers(id,name,tenant_id,admin_name,admin_login) VALUES($1,'Moved customer',$2,'Manager',$3)", [customer, tenant, `${customer}@example.test`])
    return customer
  }
  /** The onboarding a workspace provisioned here keeps. */
  const onboarded = (w: Workspace) => pool.query(`INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,stage)
    VALUES($1,$1,'issuer',1,$2,'Manager','manager@example.test',$3,$4,$5,'active')`, [w.id, 'a'.repeat(64), w.host, w.slug, w.database])
  /** The vendor's own switch of a route: the workspace stays on the shared runtime. */
  const routeOff = (w: Workspace) => pool.query('UPDATE shared_registry_bindings SET enabled=false,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [w.id])
  /** A tenant the vendor registered as dedicated: it never had a route here. */
  async function registeredDedicated() {
    const id = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,'Dedicated','saas','dedicated_managed',$2,true,'active')", [id, `dedicated-${id}`])
    return id
  }
  const operationsOn = async (id: string) => (await pool.query('SELECT operations_enabled FROM tenants WHERE id=$1', [id])).rows[0].operations_enabled
  const audits = async (subject: string, action: string) => (await pool.query('SELECT 1 FROM audit_events WHERE subject=$1 AND action LIKE $2', [subject, action])).rowCount

  /** Starts `command` while the hand-over of the workspace is written and not committed, commits it once the command waits for it, and returns the command's answer or refusal. */
  async function duringHandOver(w: Workspace, command: () => Promise<unknown>): Promise<unknown> {
    const { held, reached, release } = heldAt(pool, 'COMMIT')
    const handOver = changeHosting(held, registry, { ...who, tenantId: w.id, to: 'dedicated' })
    let late: Promise<unknown>
    try {
      await Promise.race([reached, handOver])
      late = command().then(answer => answer, error => error)
      await waitsForLock(pool)
    } finally { release() }
    expect(await handOver).toBe('moved')
    return late
  }

  describe('the resend of an invitation', () => {
    async function vendorResend(customer: string) {
      try {
        const answer = await invitationVendorHttp(pool, { method: 'POST', pathname: `/v1/commercial/customers/${customer}/invitations`, raw: '{}', issuer: actor().issuer, actor: vendor.accountId, capabilities: ['vendor.subscriptions.manage'], stepUpFresh: true })
        return { status: answer!.status, code: undefined }
      } catch (error) {
        if (error instanceof CommercialHttpError) return { status: error.status, code: error.code }
        throw error
      }
    }
    async function platformResend(customer: string) {
      const { status, data } = await askAs(pool, await grantedActor(pool, 'workspaces.admin_contact.manage'), `/v1/platform/workspaces/${customer}/invitation/resend`, { reason })
      return { status, code: (data as { code?: string }).code }
    }
    const invitations = async (customer: string) => (await pool.query('SELECT id,revoked_at FROM admin_invitations WHERE customer_id=$1 ORDER BY created_at,id', [customer])).rows

    it.each([['vendor', vendorResend], ['platform', platformResend]] as const)('is refused on the %s route once the workspace is handed over, and the earlier link stays', async (_route, resend) => {
      const w = await adopted(), customer = await customerOf(w.id)
      await onboarded(w)
      expect(await resend(customer)).toEqual({ status: 202, code: undefined })
      const before = await invitations(customer)
      expect(before).toEqual([{ id: expect.any(String), revoked_at: null }])
      await move(w, 'dedicated')
      expect(await resend(customer)).toEqual({ status: 409, code: 'tenant_hosted_elsewhere' })
      expect(await invitations(customer)).toEqual(before)
    })

    it('is refused when it started before the hand-over committed', async () => {
      const w = await adopted(), customer = await customerOf(w.id)
      await onboarded(w)
      expect(await duringHandOver(w, () => vendorResend(customer))).toEqual({ status: 409, code: 'tenant_hosted_elsewhere' })
      expect(await invitations(customer)).toEqual([])
    })

    it.each([['vendor', vendorResend], ['platform', platformResend]] as const)('is refused on the %s route for an adopted workspace, whose manager could not accept it', async (_route, resend) => {
      const w = await adopted(), customer = await customerOf(w.id)
      expect(await resend(customer)).toEqual({ status: 409, code: 'not_ready' })
      expect(await invitations(customer)).toEqual([])
    })

    it('is refused while the route of a workspace onboarded here is off, and the earlier link stays', async () => {
      const w = await adopted(), customer = await customerOf(w.id)
      await onboarded(w)
      expect(await vendorResend(customer)).toEqual({ status: 202, code: undefined })
      const before = await invitations(customer)
      await routeOff(w)
      expect(await vendorResend(customer)).toEqual({ status: 409, code: 'tenant_binding_unavailable' })
      expect(await invitations(customer)).toEqual(before)
    })
  })

  describe('the change of the manager\'s address', () => {
    const next = () => `next-${randomUUID()}@example.test`
    async function vendorPatch(customer: string, body: Record<string, unknown>) {
      const pathname = `/v1/commercial/customers/${customer}/admin-login`
      try {
        const answer = await routesB(pool, { method: 'PATCH', pathname, raw: JSON.stringify(body), issuer: actor().issuer, actor: vendor.accountId, capabilities: ['vendor.subscriptions.manage'], stepUpFresh: true }, new URL(pathname, 'http://liwan.test'))
        return { status: answer!.status, code: undefined }
      } catch (error) {
        if (error instanceof CommercialHttpError) return { status: error.status, code: error.code }
        throw error
      }
    }
    async function platformAsk(customer: string, tail: string, input: Record<string, unknown>) {
      const { status, data } = await askAs(pool, await grantedActor(pool, 'workspaces.admin_contact.manage'), `/v1/platform/workspaces/${customer}/admin-login/${tail}`, input)
      return { status, code: (data as { code?: string }).code }
    }
    const vendorChange = (customer: string) => vendorPatch(customer, { admin_login: next(), reason })
    const paths = [
      ['vendor change', vendorChange], ['vendor preview', (customer: string) => vendorPatch(customer, { admin_login: next(), dry_run: true })],
      ['platform change', (customer: string) => platformAsk(customer, 'change', { admin_login: next(), reason })], ['platform preview', (customer: string) => platformAsk(customer, 'preview', { admin_login: next() })],
    ] as const
    /** Everything the change writes for the customer. */
    const written = async (customer: string) => (await pool.query(`SELECT c.admin_login,
        (SELECT json_agg(json_build_array(i.id,i.admin_login,i.revoked_at,i.consumed_at) ORDER BY i.id) FROM admin_invitations i WHERE i.customer_id=c.id) AS invitations,
        (SELECT json_agg(o.admin_login) FROM shared_onboardings o WHERE o.control_tenant_id=c.tenant_id) AS onboarding,
        (SELECT count(*)::int FROM commercial_outbox q WHERE q.aggregate_id=c.id::text) AS mails,
        (SELECT count(*)::int FROM audit_events e WHERE e.subject=c.id::text) AS audits
      FROM customers c WHERE c.id=$1`, [customer])).rows[0]
    /** The customer of a workspace whose manager accepted an invitation, with one more link that was never used. */
    async function activatedCustomer(w: Workspace) {
      const customer = await customerOf(w.id)
      for (const consumed of [true, false]) await pool.query(`INSERT INTO admin_invitations(id,customer_id,tenant_id,admin_login,token_hash,expires_at,consumed_at)
        VALUES($1,$2,$3,$4,$5,now()+interval '1 day',CASE WHEN $6::boolean THEN now() END)`, [randomUUID(), customer, w.id, `${customer}@example.test`, randomUUID(), consumed])
      return customer
    }

    it.each(paths)('is refused on the %s for a workspace handed over, an adopted one and one whose route is off, writing nothing', async (_path, ask) => {
      const moved = await adopted(), off = await adopted()
      for (const w of [moved, off]) await onboarded(w)
      const customers = [[await activatedCustomer(moved), 'tenant_hosted_elsewhere'], [await activatedCustomer(await adopted()), 'not_ready'], [await activatedCustomer(off), 'tenant_binding_unavailable']] as const
      await move(moved, 'dedicated')
      await routeOff(off)
      for (const [customer, code] of customers) {
        const before = await written(customer)
        expect(await ask(customer)).toEqual({ status: 409, code })
        expect(await written(customer)).toEqual(before)
      }
    })

    it.each(paths)('is answered on the %s for an active workspace onboarded here', async (_path, ask) => {
      const w = await adopted()
      await onboarded(w)
      expect(await ask(await activatedCustomer(w))).toEqual({ status: 200, code: undefined })
    })

    it('is refused when it started before the hand-over committed, writing nothing', async () => {
      const w = await adopted()
      await onboarded(w)
      const customer = await activatedCustomer(w), before = await written(customer)
      expect(await duringHandOver(w, () => vendorChange(customer))).toEqual({ status: 409, code: 'tenant_hosted_elsewhere' })
      expect(await written(customer)).toEqual(before)
    })
  })

  describe('the operations switch', () => {
    it('is refused on the platform API when it started before the hand-over committed, and the operations stay on', async () => {
      const w = await adopted(), user = await grantedActor(pool, 'operations.manage')
      const answer = await duringHandOver(w, () => askAs(pool, user, `/v1/platform/workspaces/${w.id}/operations-switch/set`, { enabled: false, reason }))
      expect(answer).toMatchObject({ status: 409, data: { code: 'tenant_hosted_elsewhere' } })
      expect(await operationsOn(w.id)).toBe(true)
      expect(await audits(w.id, 'tenant.operations.%')).toBe(0)
    })

    async function grant(id: string, enabled: boolean) {
      const path = `/v1/tenants/${id}/operations-grant`, body = JSON.stringify({ enabled, reason })
      const response = await fetch(origin + path, { method: 'POST', headers: { ...vendor.headers('POST', path, body), 'content-type': 'application/json' }, body })
      return { status: response.status, data: await response.json() as Record<string, unknown> }
    }
    it('is refused on the vendor route for a workspace handed over, changing nothing', async () => {
      const w = await adopted()
      await move(w, 'dedicated')
      for (const enabled of [false, true]) expect(await grant(w.id, enabled)).toMatchObject({ status: 409, data: { code: 'tenant_hosted_elsewhere' } })
      expect(await operationsOn(w.id)).toBe(true)
      expect(await audits(w.id, 'tenant.operations.%')).toBe(0)
    })

    it('is refused on the vendor route when it started before the hand-over committed', async () => {
      const w = await adopted()
      expect(await duringHandOver(w, () => grant(w.id, false))).toMatchObject({ status: 409, data: { code: 'tenant_hosted_elsewhere' } })
      expect(await operationsOn(w.id)).toBe(true)
    })

    it.each<[string, () => Promise<string>]>([
      ['a tenant registered as dedicated', registeredDedicated],
      ['a shared workspace whose route is off, as while it is onboarded', async () => { const w = await adopted(); await routeOff(w); return w.id }],
    ])('still turns off and on through the vendor route for %s', async (_name, tenant) => {
      const id = await tenant()
      for (const enabled of [false, true]) {
        expect(await grant(id, enabled)).toMatchObject({ status: 200, data: { operations_enabled: enabled } })
        expect(await operationsOn(id)).toBe(enabled)
      }
    })
  })

  describe('the publication of a verified restore', () => {
    const runtime = { projectName: 'liwan-shared-refusals' } as SharedRuntimeConfig
    const publish = (w: Workspace, approval: string) => requestRestorePublication(pool, runtime, actor(), w.id, approval, reason)
    const requested = async (approval: string) => (await pool.query('SELECT 1 FROM shared_restore_publications WHERE approval_id=$1', [approval])).rowCount

    /** A backup of the workspace restored into a copy that has no route yet; returns the approval. */
    async function verifiedRestore(w: Workspace) {
      const backup = randomUUID(), approval = randomUUID(), backupJob = randomUUID(), target = `liwan_scratch_${hex()}`
      const insertJob = (id: string, payload: Record<string, unknown>) => pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,receipt)
        VALUES($1::uuid,$2,$1::text,$3,$4,'fixture',7,'Restore fixture','verified','{"status":"verified"}')`, [id, w.id, payload, 'c'.repeat(64)])
      await pool.query(`INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by)
        VALUES($1,$2,$3,$4,$4,'{}',$5,$5,'fixture','verified','fixture')`, [backup, w.id, w.slug, w.database, 'a'.repeat(64)])
      await insertJob(backupJob, { operation: 'backup' })
      await pool.query('INSERT INTO shared_odoo_backups(backup_id,job_id,manifest_sha256,source_registry_revision) VALUES($1,$2,$3,1)', [backup, backupJob, 'd'.repeat(64)])
      await pool.query("INSERT INTO shared_restore_approvals(id,backup_id,control_tenant_id,target_database,reason,expires_at,consumed_at) VALUES($1,$2,$3,$4,'Restore fixture',now()+interval '1 hour',now())", [approval, backup, w.id, target])
      await pool.query("INSERT INTO shared_odoo_restore_targets(approval_id,backup_id,control_tenant_id,target_database,source_binding,runtime_scope) VALUES($1,$2,$3,$4,'{}',$5)", [approval, backup, w.id, target, runtime.projectName])
      await insertJob(randomUUID(), { operation: 'restore', approvalId: approval })
      return approval
    }

    it('is refused while the workspace is handed over, and accepted once it is back', async () => {
      const w = await adopted(), approval = await verifiedRestore(w)
      await move(w, 'dedicated')
      await expect(publish(w, approval)).rejects.toMatchObject({ code: 'tenant_hosted_elsewhere', status: 409 })
      expect(await requested(approval)).toBe(0)
      await move(w, 'shared')
      expect(await publish(w, approval)).toMatchObject({ status: 'queued' })
    })

    it('is refused when it started before the hand-over committed, and for a workspace whose route is off', async () => {
      const w = await adopted(), approval = await verifiedRestore(w)
      expect(await duringHandOver(w, () => publish(w, approval))).toMatchObject({ code: 'tenant_hosted_elsewhere', status: 409 })
      const off = await adopted(), waiting = await verifiedRestore(off)
      await routeOff(off)
      await expect(publish(off, waiting)).rejects.toMatchObject({ code: 'tenant_binding_unavailable', status: 409 })
      expect([await requested(approval), await requested(waiting)]).toEqual([0, 0])
    })
  })

  it('the backup list of a workspace handed over says that a backup cannot be started', async () => {
    const w = await adopted()
    expect((await listSharedBackups(pool, w.id))!.start).toEqual({ allowed: true, reason: null, job_id: null })
    await move(w, 'dedicated')
    expect((await listSharedBackups(pool, w.id))!.start).toEqual({ allowed: false, reason: 'operations_unavailable', job_id: null })
  })

  describe('a storage request', () => {
    const ask = (on: Pool, w: Workspace, operation: 'ensure' | 'rotate') => requestTenantStorage(on, w.id, operation, actor(), reason)
    const storage = async (w: Workspace) => (await pool.query('SELECT operation,next_run_at,revision FROM tenant_storage WHERE control_tenant_id=$1', [w.id])).rows
    const stored = (w: Workspace) => pool.query("INSERT INTO tenant_storage(control_tenant_id,state,stage,next_run_at) VALUES($1,'active','verified',NULL)", [w.id])

    it.each(['ensure', 'rotate'] as const)('for %s that started before the hand-over committed is refused and leaves no run due', async operation => {
      const w = await adopted()
      await onboarded(w); await stored(w)
      expect(await duringHandOver(w, () => ask(pool, w, operation))).toMatchObject({ message: 'tenant_operations_unavailable' })
      expect(await storage(w)).toEqual([{ operation: 'ensure', next_run_at: null, revision: 1 }])
      expect(await audits(w.id, 'tenant_storage.requested')).toBe(0)
    })

    it('that came first is written, and the hand-over that waited for it refuses', async () => {
      const w = await adopted()
      await onboarded(w)
      // The hand-over holds the tenant's row while it waits; the storage row that the request then adds refers to that row, and neither blocks the other.
      const { held, reached, release } = heldAt(pool, 'INSERT INTO tenant_storage')
      const asking = ask(held, w, 'ensure')
      let handOver: Promise<unknown>
      try {
        await Promise.race([reached, asking])
        handOver = move(w, 'dedicated').then(outcome => outcome, error => error)
        await waitsForLock(pool, 'SELECT pg_advisory_xact_lock')
      } finally { release() }
      await asking
      expect(await handOver).toMatchObject({ code: 'tenant_job_open' })
      expect(await storage(w)).toEqual([{ operation: 'ensure', next_run_at: expect.any(Date), revision: 1 }])
    })

    it('is not added by a discovery while the hand-over is written and not committed', async () => {
      const w = await adopted()
      await onboarded(w)
      const { held, reached, release } = heldAt(pool, 'COMMIT')
      const handOver = changeHosting(held, registry, { ...who, tenantId: w.id, to: 'dedicated' })
      try {
        await Promise.race([reached, handOver])
        await discoverTenantStorage(pool)
      } finally { release() }
      expect(await handOver).toBe('moved')
      expect(await storage(w)).toEqual([])
    })

    it('that a discovery wrote first is seen by the hand-over, which refuses', async () => {
      const w = await adopted()
      await onboarded(w)
      const client = await pool.connect()
      let handOver: Promise<unknown>
      try {
        await client.query('BEGIN')
        await discoverTenantStorage(client as unknown as Pool)
        handOver = move(w, 'dedicated').then(outcome => outcome, error => error)
        await waitsForLock(pool, 'SELECT 1 FROM shared_registry_bindings')
      } finally {
        await client.query('COMMIT')
        client.release()
      }
      expect(await handOver).toMatchObject({ code: 'tenant_job_open' })
      expect(await storage(w)).toEqual([{ operation: 'ensure', next_run_at: expect.any(Date), revision: 1 }])
    })

    // The effect could provision a second bucket for a workspace whose bucket another host made, so an adopted workspace is refused.
    it('is refused for an adopted workspace, and adds no row', async () => {
      const w = await adopted()
      for (const operation of ['ensure', 'rotate'] as const) await expect(ask(pool, w, operation)).rejects.toThrow('tenant_operations_unavailable')
      expect(await storage(w)).toEqual([])
    })
  })

  describe('a deletion request', () => {
    const ask = (customer: string) => requestDeletion(pool, { actor: '7', client_address: '203.0.113.9', customer_id: customer, secret: 'move-refusals-secret-'.repeat(3) })
    const opened = async (customer: string) => (await pool.query('SELECT 1 FROM tenant_deletion_requests WHERE customer_id=$1', [customer])).rowCount

    it('is refused for a workspace handed over, which can still be taken back', async () => {
      const w = await adopted(), customer = await customerOf(w.id)
      await move(w, 'dedicated')
      await expect(ask(customer)).rejects.toMatchObject({ code: 'tenant_hosted_elsewhere', status: 409 })
      expect(await opened(customer)).toBe(0)
      expect(await move(w, 'shared')).toBe('moved')
      expect(await ask(customer)).toMatchObject({ state: 'requested' })
    })

    it('is refused when it started before the hand-over committed, and for a workspace whose route is off', async () => {
      const w = await adopted(), customer = await customerOf(w.id)
      expect(await duringHandOver(w, () => ask(customer))).toMatchObject({ code: 'tenant_hosted_elsewhere', status: 409 })
      const off = await adopted(), other = await customerOf(off.id)
      await routeOff(off)
      await expect(ask(other)).rejects.toMatchObject({ code: 'tenant_binding_unavailable', status: 409 })
      expect([await opened(customer), await opened(other)]).toEqual([0, 0])
    })

    it('is still accepted from a tenant registered as dedicated, which signs its own requests', async () => {
      expect(await ask(await customerOf(await registeredDedicated()))).toMatchObject({ state: 'requested' })
    })
  })
})
