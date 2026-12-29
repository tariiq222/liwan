import { identityOf, freshUser } from '../../__tests__/helpers.js'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { auditSubjectKindSchema } from '@liwan/commercial-contracts'
import {
  PLATFORM_AUDIT_NAMED_SUBJECT_KINDS, PLATFORM_READ_PAGE_SIZE, platformAuditListSchema, platformCallListSchema,
} from '@liwan/commercial-contracts/platform/read'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { grantPlatformActor } from '../../actors.js'
import { AUDIT_ROUTES } from '../audit.js'
import { runReadOnly } from './read-only-pool.js'
import { expectRefusedWithout } from './refusal.js'
import {
  askAs, auditRows, databaseMarker, expectInvalidInput, expectNoMarker, grantedActor, insertBinding, insertCustomer, insertSharedJob, insertWorkspace, iso, marker,
} from './workspace-fixtures.js'

// `feed` replaces the console's audit reader for the one test that proves the name rule on every subject kind.
const test = vi.hoisted(() => ({ feed: null as null | (() => unknown) }))
vi.mock('../../routes.js', async original => (await import('./mount-routes.js')).withRoutes(await original<typeof import('../../routes.js')>(), (await import('../audit.js')).AUDIT_ROUTES))
vi.mock('../../../audit-feed.js', async original => {
  const real = await original<typeof import('../../../audit-feed.js')>()
  return { ...real, listAudit: (...args: Parameters<typeof real.listAudit>) => (test.feed ? test.feed() : real.listAudit(...args)) }
})

const LIST = '/v1/platform/audit'
const CALLS = '/v1/platform/audit/platform-calls'

describe.skipIf(!url)('platform read: audit (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })
  beforeEach(() => { test.feed = null })

  /** A token in every fixture's actor, so the `actor` filter finds this test's rows among everything the shared database holds. */
  const token = () => `rdaudit-${randomUUID().slice(0, 12)}`

  async function insertAudit(fixture: { subject: string; reason: string; createdAt: string; actor?: string; action?: string; metadata?: unknown }) {
    await pool.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata,created_at) VALUES($1,$2,$3,$4,$5,$6,$7)',
      [randomUUID(), fixture.actor ?? 'system', fixture.action ?? 'tenant.registered', fixture.subject, fixture.reason, JSON.stringify(fixture.metadata ?? {}), fixture.createdAt])
  }
  const auditPage = async (actor: number, input: Record<string, unknown>) => platformAuditListSchema.parse((await askAs(pool, actor, LIST, input)).data)

  describe('audit.list', () => {
    it('refuses an actor without the capability with 403 and a refused audit row', async () => {
      await expectRefusedWithout(pool, 'audit.read', LIST, 'audit.list', null)
    })

    it('lists newest first with the actor name and the subject, naming the platform records and not the customer, and showing a subject only when it is an id', async () => {
      const mark = token()
      const tenant = await insertWorkspace(pool, { name: `ReadAudit-${randomUUID().slice(0, 8)}` })
      const slug = await insertBinding(pool, tenant, `${randomUUID()}.example.test`, databaseMarker())
      const customerName = marker('customer-name')
      const customer = await insertCustomer(pool, tenant, [customerName, marker('admin-name'), marker('admin-login'), marker('digest')])
      const account = (await pool.query('INSERT INTO vendor_accounts(email,display_name) VALUES($1,$2) RETURNING id', [`${randomUUID()}@example.test`, `Audit Staff ${mark}`])).rows[0].id as string
      const job = await insertSharedJob(pool, { tenant, operation: 'backup', state: 'verified', secret: marker('job'), events: ['verified'] })
      const unknown = randomUUID()
      const metadata = { note: marker('metadata') }
      const rows = [[tenant, 1], [customer, 2], [`account:${account}`, 3], [job, 4], [unknown, 5], ['free text subject', 6]] as const
      for (const [subject, offset] of rows) await insertAudit({ subject, reason: `${mark} ${offset}`, createdAt: iso(offset), actor: `account:${account}`, metadata })
      const actor = await grantedActor(pool, 'audit.read')
      const data = await auditPage(actor, { actor: mark })
      expect(data).toMatchObject({ total: 6, page: 1, page_size: PLATFORM_READ_PAGE_SIZE })
      expect(data.items.map(item => item.subject)).toEqual([null, unknown, job, `account:${account}`, customer, tenant])
      expect(data.items.map(item => [item.subject_ref.kind, item.subject_ref.name])).toEqual([
        ['other', null], ['other', null], ['shared_job', expect.stringMatching(/^backup · ReadAudit-/)], ['account', `Audit Staff ${mark}`], ['customer', null], ['tenant', expect.stringMatching(/^ReadAudit-/)],
      ])
      expect(data.items[4]!.subject_ref).toMatchObject({ customer_id: customer, tenant_id: tenant, invoice_id: null })
      expect(data.items[0]).toMatchObject({ actor: `account:${account}`, actor_name: `Audit Staff ${mark}`, action: 'tenant.registered', reason: `${mark} 6` })
      expectNoMarker(data, [customerName, metadata.note, 'metadata'])
      expect((await auditRows(pool, actor)).map(row => [row.route, row.target, row.result])).toEqual([['audit.list', null, 'authorized'], ['audit.list', null, 'succeeded']])
    })

    it('keeps a name for the platform kinds only, whatever kind the console resolves', async () => {
      const id = randomUUID()
      test.feed = () => ({
        total: auditSubjectKindSchema.options.length,
        items: auditSubjectKindSchema.options.map(kind => ({
          id: randomUUID(), actor: 'system', actor_name: null, action: 'tenant.registered', subject: id, reason: 'Fixture', created_at: new Date().toISOString(),
          subject_ref: { kind, name: `NAME-${kind}`, customer_id: id, tenant_id: id, invoice_id: id },
        })),
      })
      const data = await auditPage(await grantedActor(pool, 'audit.read'), {})
      expect(Object.fromEntries(data.items.map(item => [item.subject_ref.kind, item.subject_ref.name]))).toEqual(
        Object.fromEntries(auditSubjectKindSchema.options.map(kind => [kind, (PLATFORM_AUDIT_NAMED_SUBJECT_KINDS as readonly string[]).includes(kind) ? `NAME-${kind}` : null])),
      )
      expect(data.items.every(item => item.subject_ref.customer_id === id && item.subject_ref.invoice_id === id)).toBe(true)
    })

    it('filters by action family, actor name, customer and calendar days', async () => {
      const mark = token()
      const tenant = await insertWorkspace(pool)
      const customer = await insertCustomer(pool, tenant, [marker('customer-name')])
      const staff = (await pool.query("INSERT INTO vendor_accounts(email,display_name) VALUES($1,$2) RETURNING id", [`${randomUUID()}@example.test`, `Filter Staff ${mark}`])).rows[0].id as string
      await insertAudit({ subject: customer, reason: 'Fixture', createdAt: '2026-03-10T12:00:00Z', action: 'order.accepted', actor: `account:${staff}` })
      await insertAudit({ subject: randomUUID(), reason: 'Fixture', createdAt: '2026-03-20T12:00:00Z', action: 'plan.created', actor: mark })
      const actor = await grantedActor(pool, 'audit.read')
      const actions = async (input: Record<string, unknown>) => (await auditPage(actor, { actor: mark, ...input })).items.map(item => item.action)
      expect(await actions({})).toEqual(['plan.created', 'order.accepted'])
      expect(await actions({ action: 'order' })).toEqual(['order.accepted'])
      expect(await actions({ action: 'order.accepted' })).toEqual(['order.accepted'])
      expect(await actions({ actor: `Filter Staff ${mark}` })).toEqual(['order.accepted'])
      expect(await actions({ customer_id: customer })).toEqual(['order.accepted'])
      expect(await actions({ from: '2026-03-15' })).toEqual(['plan.created'])
      expect(await actions({ to: '2026-03-15' })).toEqual(['order.accepted'])
      expect(await actions({ from: '2026-03-10', to: '2026-03-20' })).toEqual(['plan.created', 'order.accepted'])
    })

    it('pages at 25 with the true total, answers a page beyond the end with no items, and refuses a bad input with 422', async () => {
      const mark = token()
      for (let index = 0; index < 27; index += 1) await insertAudit({ subject: randomUUID(), reason: 'Fixture', createdAt: iso(100 + index), actor: mark })
      const actor = await grantedActor(pool, 'audit.read')
      expect((await auditPage(actor, { actor: mark, page: 1 })).items).toHaveLength(25)
      expect((await auditPage(actor, { actor: mark, page: 2 })).items).toHaveLength(2)
      expect(await auditPage(actor, { actor: mark, page: 3 })).toMatchObject({ items: [], total: 27, page: 3 })
      const bad = [{ page: 0 }, { page: 10_001 }, { page: '1' }, { extra: 1 }, { action: 'Bad Action' }, { customer_id: 'nope' }, { from: '2026-02-30' }, { q: 'anything' }, { from: '2026-02-01', to: '2026-01-01' }]
      for (const input of bad) await expectInvalidInput(pool, actor, LIST, input)
    })

    it('returns no metadata, customer column, binding or token, whatever the rows and the records they point to hold', async () => {
      const mark = token()
      const tenant = await insertWorkspace(pool)
      const database = databaseMarker()
      const host = `${randomUUID()}.example.test`
      const slug = await insertBinding(pool, tenant, host, database)
      const secrets = [marker('customer'), marker('admin-name'), marker('admin-login'), marker('digest'), marker('metadata'), marker('job'), database, host, slug]
      const customer = await insertCustomer(pool, tenant, secrets.slice(0, 4))
      const job = await insertSharedJob(pool, { tenant, state: 'verified', secret: secrets[5]!, events: ['verified'] })
      for (const subject of [customer, tenant, job]) await insertAudit({ subject, reason: 'Fixture', createdAt: iso(7), actor: mark, metadata: { customer_id: customer, note: secrets[4], email: secrets[3] } })
      const actor = await grantedActor(pool, 'audit.read')
      const data = await auditPage(actor, { actor: mark })
      expect(data.total).toBe(3)
      expectNoMarker(data, [...secrets, 'metadata', 'email'])
    })

    it('returns a subject only when it is an id, and a reason only for the staff-typed actions, whatever the rows hold', async () => {
      const mark = token()
      const typed = marker('typed-login')
      const address = marker('address')
      const exception = marker('exception')
      const staffNote = marker('staff-note')
      const customerNote = marker('customer-note')
      const invoice = randomUUID()
      const rows = [
        { action: 'auth.failed', subject: `account:${typed}@x.test`, reason: typed },
        { action: 'auth.locked', subject: `ip:${address}`, reason: 'lockout' },
        { action: 'shared_job.recovery_completed', subject: randomUUID(), reason: `failed: /var/${exception}` },
        { action: 'shared_job.abandon_refused', subject: randomUUID(), reason: `refused: ${exception}` },
        { action: 'catalog.sync_failed', subject: 'v1', reason: exception },
        { action: 'invoice.voided', subject: invoice, reason: customerNote },
        { action: 'tenant.registered', subject: randomUUID(), reason: staffNote },
        { action: 'operation.health.queued', subject: randomUUID(), reason: staffNote },
        { action: 'platform_actor.granted', subject: 'platform-user:7', reason: staffNote },
      ]
      for (const [index, row] of rows.entries()) await insertAudit({ ...row, createdAt: iso(300 + index), actor: mark })
      const actor = await grantedActor(pool, 'audit.read')
      const data = await auditPage(actor, { actor: mark })
      expect(data.total).toBe(rows.length)
      const byAction = Object.fromEntries(data.items.map(item => [item.action, item]))
      expect(Object.keys(byAction)).toHaveLength(rows.length)
      expectNoMarker(data, [typed, address, exception, customerNote])
      for (const hidden of ['auth.failed', 'auth.locked', 'catalog.sync_failed']) expect(byAction[hidden]!.subject, hidden).toBeNull()
      for (const hidden of ['auth.failed', 'auth.locked', 'shared_job.recovery_completed', 'shared_job.abandon_refused', 'catalog.sync_failed', 'invoice.voided']) expect(byAction[hidden]!.reason, hidden).toBeNull()
      expect(byAction['invoice.voided']!.subject).toBe(invoice)
      for (const shown of ['tenant.registered', 'operation.health.queued', 'platform_actor.granted']) expect(byAction[shown]!.reason, shown).toBe(staffNote)
      expect(byAction['platform_actor.granted']!.subject).toBe('platform-user:7')
    })

    it('withholds the name and the reason of a plan or bundle revision offered to one customer', async () => {
      const mark = token()
      const privateName = marker('private-offer-name')
      const privateReason = marker('private-offer-reason')
      const version = `rd-${randomUUID().slice(0, 12)}`
      const bundle = randomUUID()
      const revision = randomUUID()
      await pool.query('INSERT INTO catalog_entries(id,version,solution,source_sha256) VALUES($1,$2,$3,$4)', [randomUUID(), version, '{}', 'a'.repeat(64)])
      const release = (await pool.query('INSERT INTO catalog_releases(id,catalog_version,applications,source_digest,artifact_digest) VALUES($1,$2,$3,$4,$5) RETURNING id',
        [randomUUID(), version, '[]', 'a'.repeat(64), 'b'.repeat(64)])).rows[0].id as string
      await pool.query('INSERT INTO commercial_bundles(id) VALUES($1)', [bundle])
      await pool.query(`INSERT INTO bundle_revisions(id,bundle_id,version,name,description,audience,audience_customer_id,catalog_release_id,selections,domain_limits,prices,content_digest)
        VALUES($1,$2,1,$3,'Fixture','{}',$4,$5,'{}','{}','{}','c')`, [revision, bundle, privateName, randomUUID(), release])
      for (const [offset, action] of ['bundle.revision_created', 'bundle.publish'].entries()) await insertAudit({ action, subject: revision, reason: privateReason, createdAt: iso(500 + offset), actor: mark })
      const data = await auditPage(await grantedActor(pool, 'audit.read'), { actor: mark })
      expect(data.total).toBe(2)
      expect(data.items.map(item => [item.subject_ref.kind, item.subject_ref.name, item.reason, item.subject])).toEqual([['bundle', null, null, revision], ['bundle', null, null, revision]])
      expectNoMarker(data, [privateName, privateReason])
    })

    it('returns an actor only as a label: an e-mail or a typed name becomes null and the staff display name stays', async () => {
      const mark = token()
      const plain = token()
      const typed = `Typed Name ${token()}`
      const email = `${marker('granted-by')}@example.test`.toLowerCase()
      const staff = (await pool.query('INSERT INTO vendor_accounts(email,display_name) VALUES($1,$2) RETURNING id', [`${randomUUID()}@example.test`, `Label Staff ${mark}`])).rows[0].id as string
      await insertAudit({ action: 'platform_actor.granted', subject: 'platform-user:7', reason: 'Fixture', createdAt: iso(600), actor: email })
      await insertAudit({ action: 'platform_actor.granted', subject: 'platform-user:8', reason: 'Fixture', createdAt: iso(601), actor: `account:${staff}` })
      await insertAudit({ action: 'platform_actor.granted', subject: 'platform-user:9', reason: 'Fixture', createdAt: iso(602), actor: typed })
      await insertAudit({ action: 'platform_actor.granted', subject: 'platform-user:10', reason: 'Fixture', createdAt: iso(603), actor: plain })
      const actor = await grantedActor(pool, 'audit.read')
      const labelled = await auditPage(actor, { actor: `Label Staff ${mark}` })
      expect(labelled.items.map(item => [item.actor, item.actor_name])).toEqual([[`account:${staff}`, `Label Staff ${mark}`]])
      expect((await auditPage(actor, { actor: plain })).items.map(item => item.actor)).toEqual([plain])
      const byEmail = await auditPage(actor, { actor: email })
      expect(byEmail.items.map(item => item.actor)).toEqual([null])
      expectNoMarker(byEmail, [email])
      expect((await auditPage(actor, { actor: typed })).items.map(item => item.actor)).toEqual([null])
    })

    it('has no free-text search: `q` is refused with 422, and a customer name found by no other filter', async () => {
      const mark = token()
      const tenant = await insertWorkspace(pool)
      const customerName = `Acme-${marker('customer-name')}`
      const customer = await insertCustomer(pool, tenant, [customerName])
      const invoiceNumber = `INV-${randomUUID()}`
      await insertAudit({ subject: customer, reason: 'Fixture', createdAt: iso(400), action: 'customer.admin_login_changed', actor: mark })
      const actor = await grantedActor(pool, 'audit.read')
      await expectInvalidInput(pool, actor, LIST, { q: customerName })
      await expectInvalidInput(pool, actor, LIST, { q: invoiceNumber, actor: mark })
      // The actor filter matches the actor column and staff display names only, never a customer's name.
      expect(await auditPage(actor, { actor: customerName })).toMatchObject({ items: [], total: 0 })
      expect((await auditPage(actor, { actor: mark })).total).toBe(1)
    })

    it('runs on a pool that refuses every statement that is not a read', async () => {
      const { answer, sql } = await runReadOnly(AUDIT_ROUTES.find(route => route.name === 'audit.list')!, pool, LIST, {})
      expect(answer.status).toBe(200)
      expect(sql.length).toBeGreaterThan(0)
    })
  })

  describe('audit.platform_calls', () => {
    type Call = { actor: number; route?: string; capability?: string; result?: string; target?: string | null; code?: string | null; createdAt: string }
    async function insertCall(call: Call) {
      const result = call.result ?? 'succeeded'
      await pool.query('INSERT INTO platform_audit_events(id,actor_user_id,capability,method,route,target,result,status,code,created_at) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)',
        [randomUUID(), call.actor, call.capability ?? 'workspaces.read', 'POST', call.route ?? 'workspaces.list', call.target ?? null, result, result === 'authorized' ? null : 200, call.code ?? null, call.createdAt])
    }
    const callsPage = async (actor: number, input: Record<string, unknown>) => platformCallListSchema.parse((await askAs(pool, actor, CALLS, input)).data)

    it('refuses an actor without the capability with 403 and a refused audit row', async () => {
      await expectRefusedWithout(pool, 'audit.read', CALLS, 'audit.platform_calls', null)
    })

    it('lists the calls of a user newest first, the authorized rows included, and parses with the contract', async () => {
      const user = freshUser()
      await insertCall({ actor: user, route: 'workspaces.list', result: 'authorized', createdAt: iso(1) })
      await insertCall({ actor: user, route: 'workspaces.list', result: 'succeeded', createdAt: iso(2) })
      await insertCall({ actor: user, route: 'backups.list', capability: 'backups.read', result: 'refused', code: 'forbidden', target: randomUUID(), createdAt: iso(3) })
      const actor = await grantedActor(pool, 'audit.read')
      const data = await callsPage(actor, { actor_user_id: user })
      expect(data).toMatchObject({ total: 3, page: 1, page_size: PLATFORM_READ_PAGE_SIZE })
      expect(data.items.map(item => [item.route, item.result, item.status, item.code, item.actor_user_id])).toEqual([
        ['backups.list', 'refused', 200, 'forbidden', user], ['workspaces.list', 'succeeded', 200, null, user], ['workspaces.list', 'authorized', null, null, user],
      ])
      expect((await auditRows(pool, actor)).map(row => [row.route, row.target, row.result])).toEqual([['audit.platform_calls', null, 'authorized'], ['audit.platform_calls', null, 'succeeded']])
    })

    it('filters by capability, result and route', async () => {
      const user = freshUser()
      await insertCall({ actor: user, route: 'workspaces.list', createdAt: iso(1) })
      await insertCall({ actor: user, route: 'backups.list', capability: 'backups.read', createdAt: iso(2) })
      await insertCall({ actor: user, route: 'backups.list', capability: 'backups.read', result: 'refused', createdAt: iso(3) })
      const actor = await grantedActor(pool, 'audit.read')
      const routes = async (input: Record<string, unknown>) => (await callsPage(actor, { actor_user_id: user, ...input })).items.map(item => [item.route, item.result])
      expect(await routes({ capability: 'backups.read' })).toEqual([['backups.list', 'refused'], ['backups.list', 'succeeded']])
      expect(await routes({ result: 'refused' })).toEqual([['backups.list', 'refused']])
      expect(await routes({ route: 'workspaces.list' })).toEqual([['workspaces.list', 'succeeded']])
      expect(await routes({ route: 'backups.list', result: 'succeeded', capability: 'backups.read' })).toEqual([['backups.list', 'succeeded']])
    })

    it('pages at 25 with the true total, answers a page beyond the end with no items, and refuses a bad input with 422', async () => {
      const user = freshUser()
      for (let index = 0; index < 27; index += 1) await insertCall({ actor: user, createdAt: iso(200 + index) })
      const actor = await grantedActor(pool, 'audit.read')
      expect((await callsPage(actor, { actor_user_id: user, page: 1 })).items).toHaveLength(25)
      expect((await callsPage(actor, { actor_user_id: user, page: 2 })).items).toHaveLength(2)
      expect(await callsPage(actor, { actor_user_id: user, page: 3 })).toMatchObject({ items: [], total: 27, page: 3 })
      for (const input of [{ page: 0 }, { page: 10_001 }, { page: '1' }, { extra: 1 }, { capability: 'nope' }, { result: 'nope' }, { actor_user_id: 0 }, { route: '' }]) await expectInvalidInput(pool, actor, CALLS, input)
    })

    it('returns only the call columns, whatever the grants and the audit rows of the same user hold', async () => {
      const user = freshUser()
      const secrets = [marker('granted-by'), marker('grant-reason'), marker('audit-reason'), marker('audit-metadata')]
      await grantPlatformActor(pool, { ...identityOf(user), capability: 'workspaces.read', by: secrets[0]!, reason: secrets[1]! })
      await insertAudit({ subject: `user:${user}`, reason: secrets[2]!, createdAt: iso(5), actor: `platform:${user}`, metadata: { note: secrets[3] } })
      await insertCall({ actor: user, createdAt: iso(5), target: randomUUID() })
      const actor = await grantedActor(pool, 'audit.read')
      const data = await callsPage(actor, { actor_user_id: user })
      expect(data.items).toHaveLength(1)
      expectNoMarker(data, secrets)
    })
  })
})
