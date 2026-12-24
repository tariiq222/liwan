import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { PLATFORM_READ_PAGE_SIZE, platformWorkspaceListSchema, platformWorkspaceStateSchema } from '@liwan/commercial-contracts/platform/read'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { WORKSPACES_ROUTES } from '../workspaces.js'
import { runReadOnly } from './read-only-pool.js'
import {
  askAs, auditRows, databaseMarker, expectInvalidInput, expectNoMarker, expectRefusedWithoutCapability, grantedActor, insertBinding, insertCustomer, insertLegacyOperation, insertOnboarding,
  insertWorkspace, iso, marker,
} from './workspace-fixtures.js'

vi.mock('../../routes.js', async original => (await import('./mount-routes.js')).withRoutes(await original<typeof import('../../routes.js')>(), (await import('../workspaces.js')).WORKSPACES_ROUTES))

const LIST = '/v1/platform/workspaces'
const stateOf = (id: string) => `/v1/platform/workspaces/${id}/state`

describe.skipIf(!url)('platform read: workspaces (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  const onboardings: string[] = []
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => {
    // An unfinished onboarding beside an enabled binding makes every later registry recovery on this database fail.
    await pool.query('DELETE FROM shared_onboardings WHERE request_id=ANY($1::uuid[])', [onboardings])
    await pool.end()
  })

  const prefix = () => `ReadWs-${randomUUID().slice(0, 8)}`

  describe('workspaces.list', () => {
    it('refuses an actor without the capability with 403 and a refused audit row', async () => {
      await expectRefusedWithoutCapability(pool, LIST, 'workspaces.list', null)
    })

    it('lists newest first, with the customer id only, and the answer parses with the contract', async () => {
      const name = prefix()
      const older = await insertWorkspace(pool, { name: `${name}-a`, createdAt: iso(1) })
      const newer = await insertWorkspace(pool, { name: `${name}-b`, createdAt: iso(2), mode: 'non_saas' })
      const customer = await insertCustomer(pool, older, [marker('name'), marker('admin-name'), marker('admin-login'), marker('digest')])
      const actor = await grantedActor(pool)
      const answer = await askAs(pool, actor, LIST, { q: name })
      expect(answer.status).toBe(200)
      const data = platformWorkspaceListSchema.parse(answer.data)
      expect(data).toMatchObject({ total: 2, page: 1, page_size: PLATFORM_READ_PAGE_SIZE })
      expect(data.items.map(item => item.id)).toEqual([newer, older])
      expect(data.items.map(item => item.customer_id)).toEqual([null, customer])
      expect(data.items[0]).toMatchObject({ commercial_mode: 'non_saas', hosting_model: 'shared_managed', status: 'active', operations_enabled: true, policy_revision: 2, desired_policy: { 'crm.enabled': true } })
      expect(await auditRows(pool, actor)).toEqual([
        { capability: 'workspaces.read', method: 'POST', route: 'workspaces.list', target: null, result: 'authorized', status: null, code: null },
        { capability: 'workspaces.read', method: 'POST', route: 'workspaces.list', target: null, result: 'succeeded', status: 200, code: null },
      ])
    })

    it('filters by commercial mode and matches the search text literally, whatever `%` and `_` it holds', async () => {
      const name = prefix()
      const literal = await insertWorkspace(pool, { name: `${name}-100%_x`, createdAt: iso(3) })
      await insertWorkspace(pool, { name: `${name}-100Zax`, createdAt: iso(4) })
      const nonSaas = await insertWorkspace(pool, { name: `${name}-n`, createdAt: iso(5), mode: 'non_saas' })
      const actor = await grantedActor(pool)
      const ids = async (input: Record<string, unknown>) => platformWorkspaceListSchema.parse((await askAs(pool, actor, LIST, input)).data).items.map(item => item.id)
      expect(await ids({ q: `${name}-100%_x` })).toEqual([literal])
      expect(await ids({ q: name.toLowerCase(), mode: 'non_saas' })).toEqual([nonSaas])
    })

    it('pages at 25 with the true total, answers a page beyond the end with no items, and refuses a bad page or an unknown key with 422', async () => {
      const name = prefix()
      for (let index = 0; index < 27; index += 1) await insertWorkspace(pool, { name: `${name}-${index}`, createdAt: iso(100 + index) })
      const actor = await grantedActor(pool)
      const page = async (number: number) => platformWorkspaceListSchema.parse((await askAs(pool, actor, LIST, { q: name, page: number })).data)
      expect((await page(1)).items).toHaveLength(25)
      expect((await page(2)).items).toHaveLength(2)
      expect(await page(3)).toMatchObject({ items: [], total: 27, page: 3 })
      for (const input of [{ page: 0 }, { page: 10_001 }, { page: 1.5 }, { extra: 1 }, { q: '' }, { q: 'x'.repeat(101) }, { mode: 'other' }]) await expectInvalidInput(pool, actor, LIST, input)
    })

    it('runs on a pool that refuses every statement that is not a read', async () => {
      const route = WORKSPACES_ROUTES.find(item => item.name === 'workspaces.list')!
      expect((await runReadOnly(route, pool, LIST, {})).answer.status).toBe(200)
    })

    it('returns no policy entry that is not a feature key with a flag, a limit or null, and no inventory target of another shape', async () => {
      const name = prefix()
      const tenant = await insertWorkspace(pool, { name })
      const stray = marker('stray')
      await pool.query('UPDATE tenants SET desired_policy=$2,observed_policy=$3 WHERE id=$1', [tenant,
        { 'crm.enabled': true, 'crm.users.limit': 5, [stray]: true, 'crm.note': stray, 'crm.nested': { value: stray } }, { 'crm.enabled': false, Bad: 1 }])
      const actor = await grantedActor(pool)
      const answer = await askAs(pool, actor, LIST, { q: name })
      const [item] = platformWorkspaceListSchema.parse(answer.data).items
      expect(item).toMatchObject({ desired_policy: { 'crm.enabled': true, 'crm.users.limit': 5 }, observed_policy: { 'crm.enabled': false } })
      expect(Object.keys(item!.desired_policy!)).toEqual(['crm.enabled', 'crm.users.limit'])
      expectNoMarker(answer, [stray])
    })

    it('returns no column outside the allow-list, whatever the customer and onboarding rows hold', async () => {
      const markers = ['name', 'admin-name', 'admin-login', 'digest'].map(marker)
      const host = `${marker('host')}.example.test`.toLowerCase(), database = databaseMarker()
      const tenant = await insertWorkspace(pool, { name: prefix() })
      await insertCustomer(pool, tenant, markers)
      const slug = await insertBinding(pool, tenant, host, database)
      onboardings.push(await insertOnboarding(pool, tenant, { host: marker('onboarding-host'), database: databaseMarker(), slug: `s${randomUUID().replaceAll('-', '')}`, adminLogin: marker('login'), adminName: marker('admin') }, null))
      const actor = await grantedActor(pool)
      const answer = await askAs(pool, actor, LIST, { q: (await pool.query('SELECT name FROM tenants WHERE id=$1', [tenant])).rows[0].name })
      expect(platformWorkspaceListSchema.parse(answer.data).items).toHaveLength(1)
      expectNoMarker(answer, [...markers, host, database, slug])
    })
  })

  describe('workspaces.state', () => {
    it('refuses an actor without the capability with 403 and a refused audit row naming the workspace', async () => {
      const tenant = await insertWorkspace(pool)
      await expectRefusedWithoutCapability(pool, stateOf(tenant), 'workspaces.state', tenant)
    })

    it('answers the record with its operations, five recent ones newest first, and parses with the contract', async () => {
      const tenant = await insertWorkspace(pool, { catalog: true })
      const created: string[] = []
      for (let index = 0; index < 7; index += 1) created.push(await insertLegacyOperation(pool, { tenant, createdAt: iso(200 + index) }))
      const actor = await grantedActor(pool)
      const answer = await askAs(pool, actor, stateOf(tenant))
      expect(answer.status).toBe(200)
      const data = platformWorkspaceStateSchema.parse(answer.data)
      expect(data).toMatchObject({ id: tenant, status: 'active', provisioning: null, available_operations: ['tenant.inspect', 'health', 'backup', 'tenant.entitle'] })
      expect(data.recent_operations.map(operation => operation.id)).toEqual(created.slice(2).reverse())
      expect((await auditRows(pool, actor)).map(row => [row.route, row.target, row.result])).toEqual([['workspaces.state', tenant, 'authorized'], ['workspaces.state', tenant, 'succeeded']])
    })

    it('derives the available operations from the workspace row', async () => {
      const actor = await grantedActor(pool)
      const available = async (fixture: Parameters<typeof insertWorkspace>[1]) =>
        platformWorkspaceStateSchema.parse((await askAs(pool, actor, stateOf(await insertWorkspace(pool, fixture)))).data).available_operations
      expect(await available({ operationsEnabled: false })).toEqual([])
      expect(await available({ status: 'registered', catalog: true })).toEqual(['tenant.create'])
      expect(await available({ status: 'registered' })).toEqual([])
      expect(await available({ status: 'deleting' })).toEqual([])
      expect(await available({ mode: 'non_saas', catalog: true })).toEqual(['tenant.inspect', 'health', 'backup'])
    })

    it('shows the provisioning stage of a shared onboarding without its host or first admin', async () => {
      const tenant = await insertWorkspace(pool, { status: 'provisioning' })
      const secrets = { host: marker('host'), database: databaseMarker(), slug: `s${randomUUID().replaceAll('-', '')}`, adminLogin: marker('login'), adminName: marker('admin') }
      onboardings.push(await insertOnboarding(pool, tenant, secrets, null))
      const actor = await grantedActor(pool)
      const answer = await askAs(pool, actor, stateOf(tenant))
      expect(platformWorkspaceStateSchema.parse(answer.data).provisioning).toEqual({ job_id: null, status: 'provisioning', stage: 'verifying', error_code: 'onboarding_pending' })
      expectNoMarker(answer, [secrets.host, secrets.database, secrets.slug, secrets.adminLogin, secrets.adminName])
    })

    it('answers 404 not_found, with a refused audit row, for an unknown workspace, and no route for an id that is not a uuid', async () => {
      const actor = await grantedActor(pool)
      const unknown = randomUUID()
      expect(await askAs(pool, actor, stateOf(unknown))).toEqual({ status: 404, data: { code: 'not_found', message: 'not_found' } })
      expect((await auditRows(pool, actor)).map(row => [row.target, row.result, row.status, row.code])).toEqual([[unknown, 'authorized', null, null], [unknown, 'refused', 404, 'not_found']])
      expect((await askAs(pool, actor, stateOf('not-a-uuid'))).status).toBe(404)
    })

    it('refuses an input with a key with 422', async () => {
      const actor = await grantedActor(pool)
      await expectInvalidInput(pool, actor, stateOf(await insertWorkspace(pool)), { extra: 1 })
    })

    it('returns nothing outside the allow-list from the workspace, the customer, the onboarding or the operations', async () => {
      const tenant = await insertWorkspace(pool, { catalog: true })
      const secrets = [marker('customer'), marker('admin-name'), marker('admin-login'), marker('digest')]
      await insertCustomer(pool, tenant, secrets)
      const host = `${marker('host')}.example.test`.toLowerCase(), database = databaseMarker()
      const slug = await insertBinding(pool, tenant, host, database)
      const onboarding = { host: marker('onboarding-host'), database: databaseMarker(), slug: `s${randomUUID().replaceAll('-', '')}`, adminLogin: marker('login'), adminName: marker('admin') }
      onboardings.push(await insertOnboarding(pool, tenant, onboarding, null))
      const operationSecret = marker('operation')
      await insertLegacyOperation(pool, { tenant, status: 'failed', result: { note: operationSecret, deployment_ready: false }, secret: operationSecret })
      const actor = await grantedActor(pool)
      const answer = await askAs(pool, actor, stateOf(tenant))
      expect(platformWorkspaceStateSchema.parse(answer.data).recent_operations).toHaveLength(1)
      expectNoMarker(answer, [...secrets, host, database, slug, onboarding.host, onboarding.database, onboarding.slug, onboarding.adminLogin, onboarding.adminName, operationSecret])
    })
  })

  it('mounts two routes whose patterns do not overlap the deletion withdraw route', () => {
    const withdraw = '/v1/platform/workspaces/11111111-1111-4111-8111-111111111111/deletion/withdraw'
    expect(WORKSPACES_ROUTES.map(route => route.name)).toEqual(['workspaces.list', 'workspaces.state'])
    expect(WORKSPACES_ROUTES.some(route => route.pattern.test(withdraw))).toBe(false)
  })
})
