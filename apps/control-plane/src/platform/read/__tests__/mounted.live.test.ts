import { identityOf, call, freshUser, signed } from '../../__tests__/helpers.js'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { PLATFORM_CAPABILITIES, type PlatformCapability } from '@liwan/commercial-contracts/platform'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { grantPlatformActor } from '../../actors.js'
import { PLATFORM_ROUTES, type PlatformRoute } from '../../routes.js'
import { READ_ROUTES } from '../index.js'
import { inputOf, pathOf } from './route-samples.js'

const capabilities = [...new Set(READ_ROUTES.map(route => route.capability))]

async function actorHolding(pool: Pool, held: readonly PlatformCapability[]) {
  const actor = freshUser()
  for (const capability of held) await grantPlatformActor(pool, { ...identityOf(actor), capability, by: 'test:operator', reason: 'Mounted live test grant' })
  return actor
}

const ask = async (pool: Pool, actor: number, route: PlatformRoute) => {
  const answer = await call(pool, signed({ path: pathOf(route), actor, input: inputOf(route) }))
  expect(answer, route.name).not.toBeNull()
  return answer!
}

const refusedRows = async (pool: Pool, actor: number, route: string) =>
  (await pool.query('SELECT capability,result,status,code FROM platform_audit_events WHERE actor_user_id=$1 AND route=$2', [actor, route])).rows

describe('platform read: the mounted routes', () => {
  it('has unique route names, all POST, all mounted in PLATFORM_ROUTES', () => {
    const names = READ_ROUTES.map(route => route.name)
    expect(new Set(names).size).toBe(names.length)
    expect(READ_ROUTES.every(route => route.method === 'POST')).toBe(true)
    for (const route of READ_ROUTES) expect(PLATFORM_ROUTES).toContain(route)
    expect(new Set(PLATFORM_ROUTES.map(route => route.name)).size).toBe(PLATFORM_ROUTES.length)
  })

  it('every read route has a distinct, matching, non-overlapping path', () => {
    const paths = READ_ROUTES.map(pathOf)
    expect(new Set(paths).size).toBe(paths.length)
    for (const route of READ_ROUTES) {
      const hits = PLATFORM_ROUTES.filter(other => other.pattern.test(pathOf(route)))
      expect(hits.map(hit => hit.name), route.name).toEqual([route.name])
    }
  })
})

describe.skipIf(!url)('platform read: the mounted routes (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  for (const route of READ_ROUTES) {
    it(`${route.name}: refused without ${route.capability}, answered with it`, async () => {
      const other = capabilities.find(capability => capability !== route.capability)!
      const without = await actorHolding(pool, [other])
      const refused = await ask(pool, without, route)
      expect(refused).toEqual({ status: 403, data: { code: 'forbidden', message: 'Forbidden' } })
      expect(await refusedRows(pool, without, route.name)).toEqual([{ capability: route.capability, result: 'refused', status: 403, code: 'forbidden' }])

      const exact = await actorHolding(pool, [route.capability])
      const answered = await ask(pool, exact, route)
      // 404: the sample id names no record. 409: `backups.workspace` outside shared tenancy. A 503 is a failure (a response the contract refused).
      expect([200, 404, 409], `${route.name} answered ${JSON.stringify(answered.data)}`).toContain(answered.status)
      expect((await refusedRows(pool, exact, route.name)).map(row => row.code)).not.toContain('forbidden')
    })

    it(`${route.name}: holding every other capability is not enough`, async () => {
      const everythingElse = PLATFORM_CAPABILITIES.filter(capability => capability !== route.capability)
      const actor = await actorHolding(pool, everythingElse)
      expect((await ask(pool, actor, route)).status).toBe(403)
      expect((await refusedRows(pool, actor, route.name)).map(row => row.result)).toEqual(['refused'])
    })
  }
})
