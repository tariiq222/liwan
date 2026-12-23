import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { PLATFORM_READ_PAGE_SIZE, platformOperationDetailSchema, platformOperationListSchema } from '@liwan/commercial-contracts/platform/read'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { OPERATIONS_ROUTES } from '../operations.js'
import { runReadOnly } from './read-only-pool.js'
import {
  askAs, auditRows, databaseMarker, expectInvalidInput, expectNoMarker, expectRefusedWithoutCapability, grantedActor, insertBinding, insertCustomer, insertJobRequest, insertLegacyOperation,
  insertOperationEvent, insertRestorePublication, insertSharedJob, insertWorkspace, iso, marker,
} from './workspace-fixtures.js'

vi.mock('../../routes.js', async original => (await import('./mount-routes.js')).withRoutes(await original<typeof import('../../routes.js')>(), (await import('../operations.js')).OPERATIONS_ROUTES))

const LIST = '/v1/platform/operations'
const detailOf = (id: string) => `/v1/platform/operations/${id}`

describe.skipIf(!url)('platform read: operations (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  /** A workspace with a registry binding, which a shared job needs. */
  async function sharedWorkspace() {
    const tenant = await insertWorkspace(pool, { name: `ReadOps-${randomUUID().slice(0, 8)}` })
    const slug = await insertBinding(pool, tenant, `${randomUUID()}.example.test`, databaseMarker())
    return { tenant, slug }
  }
  const listOf = async (actor: number, input: Record<string, unknown>) => platformOperationListSchema.parse((await askAs(pool, actor, LIST, input)).data)

  describe('operations.list', () => {
    it('refuses an actor without the capability with 403 and a refused audit row', async () => {
      await expectRefusedWithoutCapability(pool, LIST, 'operations.list', null)
    })

    it('merges the legacy queue and the shared jobs newest first, with the workspace and its customer id, and parses with the contract', async () => {
      const { tenant } = await sharedWorkspace()
      const customer = await insertCustomer(pool, tenant, [marker('name')])
      const legacy = await insertLegacyOperation(pool, { tenant, type: 'health', status: 'failed', stage: 'done', createdAt: iso(10) })
      const shared = await insertSharedJob(pool, { tenant, operation: 'backup', state: 'verified', createdAt: iso(20), secret: marker('job'), events: ['verified'] })
      const actor = await grantedActor(pool)
      const data = await listOf(actor, { workspace_id: tenant })
      expect(data).toMatchObject({ total: 2, page: 1, page_size: PLATFORM_READ_PAGE_SIZE })
      expect(data.items.map(item => [item.id, item.source, item.status, item.customer_id])).toEqual([[shared, 'shared', 'verified', customer], [legacy, 'legacy', 'failed', customer]])
      expect(data.items[0]).toMatchObject({ type: 'backup', stage: 'verified', reason: 'shared_execution_verified', updated_at: null, workspace_id: tenant })
      expect(data.items[0]!.last_event_at).not.toBeNull()
      expect(data.items[1]).toMatchObject({ last_event_at: null, reason: 'Fixture reason' })
      expect((await auditRows(pool, actor)).map(row => [row.route, row.target, row.result])).toEqual([['operations.list', null, 'authorized'], ['operations.list', null, 'succeeded']])
    })

    it('filters by status, including the groups the overview counts', async () => {
      const { tenant } = await sharedWorkspace()
      const failed = await insertLegacyOperation(pool, { tenant, status: 'failed', createdAt: iso(1) })
      await insertLegacyOperation(pool, { tenant, status: 'succeeded', createdAt: iso(2) })
      const stuck = await insertSharedJob(pool, { tenant, state: 'needs_intervention', createdAt: iso(3), secret: marker('job') })
      const queued = await insertLegacyOperation(pool, { tenant, status: 'queued', createdAt: iso(4) })
      const actor = await grantedActor(pool)
      const ids = async (status: string) => (await listOf(actor, { workspace_id: tenant, status })).items.map(item => item.id)
      expect(await ids('attention')).toEqual([stuck, failed])
      expect(await ids('pending')).toEqual([queued])
      expect(await ids('succeeded')).toHaveLength(1)
    })

    it('names an on-demand backup as itself, in the list and in the detail', async () => {
      const { tenant } = await sharedWorkspace()
      const job = await insertSharedJob(pool, { tenant, operation: 'capture', state: 'verified', secret: marker('job'), events: ['started', 'verified'] })
      const actor = await grantedActor(pool)
      expect((await listOf(actor, { workspace_id: tenant })).items).toMatchObject([{ id: job, type: 'capture', status: 'verified' }])
      expect((await askAs(pool, actor, detailOf(job), { source: 'shared' })).data).toMatchObject({ id: job, type: 'capture', status: 'verified', retry: { allowed: false } })
    })

    it('says a failed on-demand backup failed, and that an operator abandoned any other failed job', async () => {
      const { tenant } = await sharedWorkspace()
      const capture = await insertSharedJob(pool, { tenant, operation: 'capture', state: 'failed', createdAt: iso(2), secret: marker('job') })
      const backup = await insertSharedJob(pool, { tenant, operation: 'backup', state: 'failed', createdAt: iso(1), secret: marker('job') })
      const actor = await grantedActor(pool)
      expect((await listOf(actor, { workspace_id: tenant })).items.map(item => [item.id, item.reason])).toEqual([[capture, 'shared_execution_failed'], [backup, 'shared_execution_abandoned']])
      expect((await askAs(pool, actor, detailOf(capture), { source: 'shared' })).data).toMatchObject({ status: 'failed', reason: 'shared_execution_failed' })
    })

    it('pages at 25 with the true total, answers a page beyond the end with no items, and refuses a bad input with 422', async () => {
      const tenant = await insertWorkspace(pool)
      for (let index = 0; index < 27; index += 1) await insertLegacyOperation(pool, { tenant, createdAt: iso(300 + index) })
      const actor = await grantedActor(pool)
      expect((await listOf(actor, { workspace_id: tenant, page: 1 })).items).toHaveLength(25)
      expect((await listOf(actor, { workspace_id: tenant, page: 2 })).items).toHaveLength(2)
      expect(await listOf(actor, { workspace_id: tenant, page: 3 })).toMatchObject({ items: [], total: 27, page: 3 })
      for (const input of [{ page: 0 }, { page: 10_001 }, { extra: 1 }, { workspace_id: 'nope' }, { status: 'bogus' }]) await expectInvalidInput(pool, actor, LIST, input)
    })

    it('runs on a pool that refuses every statement that is not a read', async () => {
      const route = OPERATIONS_ROUTES.find(item => item.name === 'operations.list')!
      expect((await runReadOnly(route, pool, LIST, {})).answer.status).toBe(200)
    })

    it('returns no column outside the allow-list, whatever the queue, the jobs, the customer and the binding hold', async () => {
      const { tenant } = await sharedWorkspace()
      const secrets = [marker('legacy'), marker('job'), marker('evidence'), marker('customer'), marker('admin-login'), marker('request-error'), marker('digest')]
      await insertCustomer(pool, tenant, [secrets[3]!, marker('admin-name'), secrets[4]!, secrets[6]!])
      const legacy = await insertLegacyOperation(pool, { tenant, status: 'failed', result: { note: secrets[0], deployment_ready: false }, secret: secrets[0]!, createdAt: iso(1) })
      const job = await insertSharedJob(pool, { tenant, state: 'needs_intervention', secret: secrets[1]!, createdAt: iso(2), events: ['needs_intervention'], evidence: secrets[2]! })
      await insertJobRequest(pool, 'shared_job_abandonments', job, 'failed', secrets[5]!, secrets[1]!)
      const actor = await grantedActor(pool)
      const answer = await askAs(pool, actor, LIST, { workspace_id: tenant })
      expect((await listOf(actor, { workspace_id: tenant })).items.map(item => item.id)).toEqual([job, legacy])
      expectNoMarker(answer, secrets)
    })
  })

  describe('operations.get', () => {
    it('refuses an actor without the capability with 403 and a refused audit row naming the operation', async () => {
      const id = randomUUID()
      await expectRefusedWithoutCapability(pool, detailOf(id), 'operations.get', id, { source: 'legacy' })
    })

    it('answers a legacy operation with its events and the console\'s retry rule', async () => {
      const tenant = await insertWorkspace(pool)
      const retryable = await insertLegacyOperation(pool, { tenant, type: 'health', status: 'failed', stage: 'deployment_incomplete', result: { deployment_ready: false } })
      await insertOperationEvent(pool, retryable, 'queued', 'queued')
      await insertOperationEvent(pool, retryable, 'deployment_incomplete', 'failed')
      const backup = await insertLegacyOperation(pool, { tenant, type: 'backup', status: 'failed', result: { consistency: 'UNVERIFIED' } })
      const done = await insertLegacyOperation(pool, { tenant, type: 'health', status: 'succeeded', result: { ok: true } })
      const actor = await grantedActor(pool)
      const get = async (id: string) => platformOperationDetailSchema.parse((await askAs(pool, actor, detailOf(id), { source: 'legacy' })).data)
      const first = await get(retryable)
      expect(first).toMatchObject({ id: retryable, source: 'legacy', workspace_id: tenant, abandonment: null, recovery: null, publication: null, deployment_incomplete: true, backup_unverified: false, retry: { allowed: true, reason: null } })
      expect(first.events.map(event => [event.stage, event.status])).toEqual([['queued', 'queued'], ['deployment_incomplete', 'failed']])
      expect(await get(backup)).toMatchObject({ backup_unverified: true, deployment_incomplete: false, retry: { allowed: false, reason: 'only_failed_read_operation' } })
      expect(await get(done)).toMatchObject({ retry: { allowed: false, reason: 'only_failed_read_operation' } })
    })

    it('answers a shared job with its events, request states, restore publication and no retry, and never the error text or the host', async () => {
      const { tenant, slug } = await sharedWorkspace()
      const secrets = { job: marker('job'), evidence: marker('evidence'), error: marker('request-error'), host: marker('published-host'), scope: marker('scope') }
      const approval = randomUUID()
      const job = await insertSharedJob(pool, { tenant, operation: 'restore', state: 'verified', approvalId: approval, secret: secrets.job, events: ['prepared', 'verified'], evidence: secrets.evidence })
      await insertJobRequest(pool, 'shared_job_abandonments', job, 'failed', secrets.error, secrets.job)
      await insertJobRequest(pool, 'shared_job_recoveries', job, 'pending', null, secrets.job)
      await insertRestorePublication(pool, tenant, slug, approval, { host: secrets.host, scope: secrets.scope })
      const actor = await grantedActor(pool)
      const answer = await askAs(pool, actor, detailOf(job), { source: 'shared' })
      const data = platformOperationDetailSchema.parse(answer.data)
      expect(data).toMatchObject({ id: job, source: 'shared', type: 'restore', status: 'verified', publication: { status: 'published', code: 'published_code' }, retry: { allowed: false, reason: 'shared_not_retryable' }, deployment_incomplete: false, backup_unverified: false })
      expect(data.abandonment).toEqual({ state: 'failed', requested_at: expect.any(String) })
      expect(data.recovery).toEqual({ state: 'pending', requested_at: expect.any(String) })
      expect(data.events.map(event => [event.stage, event.status])).toEqual([['prepared', 'running'], ['verified', 'verified']])
      expectNoMarker(answer, Object.values(secrets))
    })

    it('answers 404 not_found, with a refused audit row, for an unknown id and for an id of the other source', async () => {
      const tenant = await insertWorkspace(pool)
      const legacy = await insertLegacyOperation(pool, { tenant })
      const actor = await grantedActor(pool)
      const unknown = randomUUID()
      expect(await askAs(pool, actor, detailOf(unknown), { source: 'shared' })).toEqual({ status: 404, data: { code: 'not_found', message: 'not_found' } })
      expect((await askAs(pool, actor, detailOf(legacy), { source: 'shared' })).status).toBe(404)
      expect((await askAs(pool, actor, detailOf(unknown), { source: 'legacy' })).status).toBe(404)
      expect((await auditRows(pool, actor)).filter(row => row.result === 'refused').map(row => [row.target, row.status, row.code])).toEqual([[unknown, 404, 'not_found'], [legacy, 404, 'not_found'], [unknown, 404, 'not_found']])
      expect((await askAs(pool, actor, detailOf('not-a-uuid'), { source: 'legacy' })).status).toBe(404)
    })

    it('requires a source and refuses a key it does not know with 422', async () => {
      const actor = await grantedActor(pool)
      const id = detailOf(randomUUID())
      for (const input of [{}, { source: 'other' }, { source: 'legacy', extra: 1 }]) await expectInvalidInput(pool, actor, id, input)
    })

    it('returns no stored result, payload, host or error text of a legacy operation', async () => {
      const tenant = await insertWorkspace(pool)
      const secret = marker('legacy')
      const operation = await insertLegacyOperation(pool, { tenant, status: 'failed', result: { note: secret, deployment_ready: false, consistency: 'UNVERIFIED' }, secret })
      const actor = await grantedActor(pool)
      const answer = await askAs(pool, actor, detailOf(operation), { source: 'legacy' })
      expect(platformOperationDetailSchema.parse(answer.data).deployment_incomplete).toBe(true)
      expectNoMarker(answer, [secret])
    })
  })

  it('mounts two routes', () => {
    expect(OPERATIONS_ROUTES.map(route => route.name)).toEqual(['operations.list', 'operations.get'])
  })
})
