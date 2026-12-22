import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { PLATFORM_READ_PAGE_SIZE, platformDemoListSchema } from '@liwan/commercial-contracts/platform/read'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { spyOn } from '../../__tests__/helpers.js'
import { DEMOS_ROUTES } from '../demos.js'
import { askAs, auditRows, expectInvalidInput, expectRefusedWithoutCapability, grantedActor, } from './workspace-fixtures.js'

vi.mock('../../routes.js', async original => (await import('./mount-routes.js')).withRoutes(await original<typeof import('../../routes.js')>(), (await import('../demos.js')).DEMOS_ROUTES))

const LIST = '/v1/platform/demos'

describe.skipIf(!url)('platform read: demos (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  it('refuses an actor without the capability with 403 and a refused audit row', async () => {
    await expectRefusedWithoutCapability(pool, LIST, 'demos.list', null)
  })

  it('answers a typed empty list that says the demo workspaces are not built', async () => {
    const actor = await grantedActor(pool)
    const answer = await askAs(pool, actor, LIST, { page: 3 })
    expect(answer.status).toBe(200)
    expect(platformDemoListSchema.parse(answer.data)).toEqual({ items: [], total: 0, page: 3, page_size: PLATFORM_READ_PAGE_SIZE, note: 'demo_workspaces_not_built' })
    expect((await auditRows(pool, actor)).map(row => [row.route, row.result, row.status])).toEqual([['demos.list', 'authorized', null], ['demos.list', 'succeeded', 200]])
  })

  it('refuses a bad page or an unknown key with 422', async () => {
    const actor = await grantedActor(pool)
    for (const input of [{ page: 0 }, { page: 10_001 }, { extra: 1 }]) await expectInvalidInput(pool, actor, LIST, input)
  })

  it('runs no query, because no demo table exists yet', async () => {
    const [route] = DEMOS_ROUTES
    const spy = spyOn(pool)
    await route!.handler({ pool: spy.pool, actor_user_id: 1, match: route!.pattern.exec(LIST)!, input: { page: 1 } })
    expect(spy.sql).toEqual([])
  })
})
