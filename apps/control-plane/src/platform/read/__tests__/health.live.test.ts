import { fixtureAuthority } from '../../__tests__/helpers.js'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { platformHealthSchema } from '@liwan/commercial-contracts/platform/read'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { HEALTH_ROUTES } from '../health.js'
import { runReadOnly } from './read-only-pool.js'
import { expectRefusedWithout } from './refusal.js'
import { askAs, auditRows, expectInvalidInput, expectNoMarker, grantedActor, insertWorkspace, marker } from './workspace-fixtures.js'

vi.mock('../../routes.js', async original => (await import('./mount-routes.js')).withRoutes(await original<typeof import('../../routes.js')>(), (await import('../health.js')).HEALTH_ROUTES))

const PATH = '/v1/platform/health'
const [route] = HEALTH_ROUTES

describe.skipIf(!url)('platform read: health (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  it('refuses an actor without the capability with 403 and a refused audit row', async () => {
    await expectRefusedWithout(pool, 'health.read', PATH, 'health.components', null)
  })

  it('answers every component in the fixed order and the counters, and parses with the contract', async () => {
    await insertWorkspace(pool)
    const actor = await grantedActor(pool, 'health.read')
    const answer = await askAs(pool, actor, PATH)
    expect(answer.status).toBe(200)
    const data = platformHealthSchema.parse(answer.data)
    expect(data.components.map(item => item.component)).toEqual(['shared_worker', 'commercial_scheduler', 'payment_adapter', 'mail_adapter', 'alert_channel', 'api_payment_adapter'])
    expect(data.counters.workspaces).toBeGreaterThanOrEqual(1)
    expect(data.counters.active_workspaces).toBeGreaterThanOrEqual(1)
    expect((await auditRows(pool, actor)).map(row => [row.route, row.target, row.result])).toEqual([['health.components', null, 'authorized'], ['health.components', null, 'succeeded']])
  })

  it('runs on a pool that refuses every statement that is not a read', async () => {
    expect((await runReadOnly(route!, pool, PATH)).answer.status).toBe(200)
  })

  it('takes no input: an unknown key is refused with 422', async () => {
    await expectInvalidInput(pool, await grantedActor(pool, 'health.read'), PATH, { extra: 1 })
  })
})

// The heartbeat table is one row per component for the whole database, so the allow-list is proved on a pool that answers with chosen rows.
describe('platform read: health answer', () => {
  const at = '2026-12-22T10:00:00Z'
  const row = (component: string, state: string, detail: unknown) => ({ component, state, since: state === 'never_seen' ? null : at, last_beat_at: state === 'never_seen' ? null : at, detail, down: false })
  function poolWith(rows: unknown[], counts: Record<string, unknown>) {
    return {
      async query(sql: string) {
        if (sql.includes('service_health_states')) return { rows }
        if (sql.includes('pending_operations')) return { rows: [counts] }
        throw new Error(`unexpected SQL: ${sql}`)
      },
    } as unknown as Pool
  }
  const run = (pool: Pool) => route!.handler({ pool, actor: fixtureAuthority(1), match: [] as unknown as RegExpExecArray, input: {} })
  const counts = { tenants: 5, active: 3, pending_operations: 2, failed_operations: 1, last_health_at: new Date('2026-12-21T08:00:00Z') }

  it('keeps the fixed detail keys, drops the others, and drops a value of the wrong type', async () => {
    const secrets = [marker('extra'), marker('message'), marker('ticks'), marker('never-seen'), marker('count')]
    const { status, data } = await run(poolWith([
      row('shared_worker', 'ok', {}),
      row('commercial_scheduler', 'ok', { ticks: 4, last_billing_at: at, failed_jobs: ['billing'], secret: secrets[0] }),
      row('payment_adapter', 'unavailable', { available: false, code: 'ECONNREFUSED', message: secrets[1], ticks: secrets[2] }),
      row('mail_adapter', 'never_seen', { available: true, note: secrets[3] }),
      row('alert_channel', 'ok', { available: true, code: secrets[4]!.repeat(2) }),
      row('api_payment_adapter', 'ok', null),
    ], { ...counts, secret: marker('counter') }))
    expect(status).toBe(200)
    const health = platformHealthSchema.parse(data)
    expect(health.components.map(item => item.detail)).toEqual([
      {}, { ticks: 4, last_billing_at: at, failed_jobs: ['billing'] }, { available: false, code: 'ECONNREFUSED' }, null, { available: true }, null,
    ])
    expect(health.counters).toEqual({ workspaces: 5, active_workspaces: 3, pending_operations: 2, failed_operations: 1, last_health_at: '2026-12-21T08:00:00.000Z' })
    expectNoMarker(data, [...secrets, 'secret', 'down'])
  })

  it('lets a table that cannot be read fail the call instead of answering without it', async () => {
    const broken = { async query() { throw new Error('relation does not exist') } } as unknown as Pool
    await expect(run(broken)).rejects.toThrow('relation does not exist')
  })
})
