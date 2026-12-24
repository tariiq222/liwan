import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { PLATFORM_READ_PAGE_SIZE, platformDemoListSchema } from '@liwan/commercial-contracts/platform/read'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { acceptedRequest, resetDemo, VISITOR } from '../../../demo/__tests__/support-engine.js'
import { askAs, auditRows, expectInvalidInput, expectNoMarker, expectRefusedWithoutCapability, grantedActor, iso } from './workspace-fixtures.js'

vi.mock('../../routes.js', async original => (await import('./mount-routes.js')).withRoutes(await original<typeof import('../../routes.js')>(), (await import('../demos.js')).DEMOS_ROUTES))

const LIST = '/v1/platform/demos'

type Session = { state?: 'provisioning' | 'active' | 'dropping' | 'dropped' | 'failed'; createdAt?: number; extended?: number; lead?: number | null }

describe.skipIf(!url)('platform read: demos (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await resetDemo(pool) })
  afterAll(async () => { await resetDemo(pool); await pool.end() })

  /** One demo row in the given state, and everything of its request that the list must not return. */
  async function insertDemo({ state = 'active', createdAt = 0, extended = 0, lead = 7 }: Session = {}) {
    const request = await acceptedRequest(pool, undefined, lead ?? 1)
    if (lead === null) await pool.query("UPDATE demo_requests SET intake_state='pending', lead_id=NULL WHERE id=$1", [request.requestId])
    const slug = `demo-${randomUUID().replaceAll('-', '').slice(0, 12)}`
    const emailKey = (await pool.query<{ key: string }>("SELECT encode(email_key, 'hex') AS key FROM demo_requests WHERE id=$1", [request.requestId])).rows[0]!.key
    const ended = state === 'dropping' || state === 'dropped' || state === 'failed'
    await pool.query(
      `INSERT INTO demo_sessions(id, request_id, email_key, slug, host, state, end_reason, ended_at, dropped_at, applied_expires_at, created_at, expires_at, extended_count)
       VALUES($1, $2, decode($3, 'hex'), $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)`,
      [randomUUID(), request.requestId, emailKey, slug, `${slug}.demo.example.test`, state, ended ? 'expired' : null, ended ? iso(createdAt + 60) : null,
        state === 'dropped' ? iso(createdAt + 120) : null, state === 'active' ? iso(createdAt + 86_400) : null, iso(createdAt), iso(createdAt + 86_400), extended])
    return { slug, secrets: [request.email, emailKey, request.requestId, VISITOR.name, VISITOR.company, VISITOR.mobile, VISITOR.pageUrl] }
  }

  it('refuses an actor without the capability with 403 and a refused audit row', async () => {
    await expectRefusedWithoutCapability(pool, LIST, 'demos.list', null)
  })

  it('answers an empty page when there is no demo', async () => {
    const actor = await grantedActor(pool)
    const answer = await askAs(pool, actor, LIST)
    expect(answer.status).toBe(200)
    expect(platformDemoListSchema.parse(answer.data)).toEqual({ items: [], total: 0, page: 1, page_size: PLATFORM_READ_PAGE_SIZE })
    expect((await auditRows(pool, actor)).map(row => [row.route, row.result, row.status])).toEqual([['demos.list', 'authorized', null], ['demos.list', 'succeeded', 200]])
  })

  it('lists every state, newest first, with its expiry, extensions and lead, and nothing of the visitor', async () => {
    const provisioning = await insertDemo({ state: 'provisioning', createdAt: 500, lead: null })
    const active = await insertDemo({ state: 'active', createdAt: 400, extended: 2, lead: 11 })
    const dropping = await insertDemo({ state: 'dropping', createdAt: 300, lead: 12 })
    const dropped = await insertDemo({ state: 'dropped', createdAt: 200, lead: 13 })
    const failed = await insertDemo({ state: 'failed', createdAt: 100, lead: 14 })
    const answer = await askAs(pool, await grantedActor(pool), LIST)
    expect(answer.status).toBe(200)
    const item = (slug: string, state: string, createdAt: number, extended: number, lead: number | null) =>
      ({ slug, workspace_id: null, state, created_at: iso(createdAt), expires_at: iso(createdAt + 86_400), extended_count: extended, lead_id: lead })
    expect(answer.data).toEqual({
      items: [
        item(provisioning.slug, 'provisioning', 500, 0, null), item(active.slug, 'active', 400, 2, 11), item(dropping.slug, 'dropping', 300, 0, 12),
        item(dropped.slug, 'dropped', 200, 0, 13), item(failed.slug, 'failed', 100, 0, 14),
      ],
      total: 5, page: 1, page_size: PLATFORM_READ_PAGE_SIZE,
    })
    expectNoMarker(answer.data, [provisioning, active, dropping, dropped, failed].flatMap(demo => demo.secrets))
  })

  it('pages the list and keeps the total beyond the last row', async () => {
    const slugs: string[] = []
    for (let second = 0; second <= PLATFORM_READ_PAGE_SIZE; second++) slugs.push((await insertDemo({ createdAt: second })).slug)
    const actor = await grantedActor(pool)
    const pageOf = async (page: number) => platformDemoListSchema.parse((await askAs(pool, actor, LIST, { page })).data)
    const [first, second, third] = [await pageOf(1), await pageOf(2), await pageOf(3)]
    expect([...first.items, ...second.items].map(demo => demo.slug)).toEqual([...slugs].reverse())
    expect([first.items.length, second.items.length, third.items.length]).toEqual([PLATFORM_READ_PAGE_SIZE, 1, 0])
    expect([first.total, second.total, third.total]).toEqual([slugs.length, slugs.length, slugs.length])
  })

  it('refuses a bad page or an unknown key with 422', async () => {
    const actor = await grantedActor(pool)
    for (const input of [{ page: 0 }, { page: 10_001 }, { extra: 1 }]) await expectInvalidInput(pool, actor, LIST, input)
  })
})
