import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { randomInt, randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { platformSubscriptionStateSchema } from '@liwan/commercial-contracts/platform/read'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { seedSubscription } from '../../../billing-source/__tests__/source-support.js'
import { MAPPING, seedTenant } from '../../../billing-source/__tests__/support.js'
import { recordUsage } from '../../../commercial/usage.js'
import { insertRelease, markApplied, revokeUnapplied } from '../../../entitlements/store.js'
import { askAs, auditRows, expectInvalidInput, expectNoMarker, expectRefusedWithoutCapability, grantedActor, marker } from './workspace-fixtures.js'

const mapping = vi.hoisted(() => ({ path: '' }))

vi.mock('../../routes.js', async original => (await import('./mount-routes.js')).withRoutes(await original<typeof import('../../routes.js')>(),
  (await import('../subscriptions.js')).createSubscriptionRoutes(() => ({ billingSourceMappingPath: mapping.path }))))

const stateOf = (id: number) => `/v1/platform/subscriptions/${id}/state`
const lines = [{ product_code: 'APP-CRM', quantity: 1, free_until: null }]
const entitlement = { modules: ['crm'], features: { 'crm.enabled': true, 'users.limit': 3 }, digest: 'd', compiler_version: 'c' }

describe.skipIf(!url)('platform read: subscriptions (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  const seeded: number[] = []
  let directory = ''

  beforeAll(async () => {
    await migrate(pool)
    directory = mkdtempSync(join(tmpdir(), 'platform-subscriptions-'))
    mapping.path = join(directory, 'mapping.json')
    writeFileSync(mapping.path, JSON.stringify(MAPPING))
  })
  afterAll(async () => {
    // A leftover subscription would be evaluated by the billing source's periodic pass in other files.
    await pool.query('DELETE FROM billing_source_subscriptions WHERE subscription_id=ANY($1::bigint[])', [seeded])
    rmSync(directory, { recursive: true, force: true })
    await pool.end()
  })

  async function subscription(tenantId?: string) {
    const id = randomInt(1, 2 ** 47)
    await seedSubscription(pool, { id, tenantId, lines })
    seeded.push(id)
    return id
  }
  const stateAs = async (id: number) => platformSubscriptionStateSchema.parse((await askAs(pool, await grantedActor(pool), stateOf(id))).data)
  const release = (tenantId: string, source: 'billing_source' | 'manual') => ({ id: randomUUID(), tenantId, source, revisionId: randomUUID(), entitlement })

  it('refuses an actor without the capability with 403 and a refused audit row', async () => {
    const id = await subscription()
    await expectRefusedWithoutCapability(pool, stateOf(id), 'subscriptions.state', String(id))
  })

  it('answers every field of a delivered subscription, writes the audit rows and returns nothing else of the snapshot', async () => {
    const tenant = await seedTenant(pool)
    const id = await subscription(tenant)
    const secret = marker('portal')
    await pool.query(`UPDATE billing_source_subscriptions SET snapshot=jsonb_set(snapshot,'{customer_portal_url}',to_jsonb($2::text)) WHERE subscription_id=$1`, [id, `https://example.test/${secret}`])
    const first = release(tenant, 'billing_source'), second = release(tenant, 'billing_source'), pending = release(tenant, 'billing_source')
    for (const item of [first, second, pending]) await insertRelease(pool, item)
    await markApplied(pool, first.id)
    await markApplied(pool, second.id)
    await revokeUnapplied(pool, tenant, 'billing_source')
    await recordUsage(pool, { tenant_id: tenant, observed_at: new Date(), metrics: { 'users.limit': 2 }, source: 'test' })
    const actor = await grantedActor(pool)
    const answer = await askAs(pool, actor, stateOf(id))
    expect(answer.status).toBe(200)
    const data = platformSubscriptionStateSchema.parse(answer.data)
    expect(data).toMatchObject({
      subscription_id: id, status: 'active', hold: null, source: 'billing_source', entitlement: { status: 'active', suspension_reason: null },
      workspace: { id: tenant, host: expect.stringMatching(/\.example\.test$/) }, applied: { release_id: second.id, features: entitlement.features },
      usage: { metrics: { 'users.limit': 2 } }, mapping_available: true, product_lines: [{ product_code: 'APP-CRM', quantity: 1, kind: 'app', application: 'crm' }],
    })
    expect(data.releases.map(item => [item.release_id, item.applied_at !== null])).toEqual([[first.id, true], [second.id, true], [pending.id, false]])
    expect(data.first_applied_at).toBe(data.releases[0]!.applied_at)
    expectNoMarker(answer, [secret])
    expect((await auditRows(pool, actor)).map(row => [row.route, row.target, row.result, row.status])).toEqual([
      ['subscriptions.state', String(id), 'authorized', null], ['subscriptions.state', String(id), 'succeeded', 200],
    ])
  })

  it('says which source feeds a workspace the billing source does not, and why the subscription is held', async () => {
    const tenant = await seedTenant(pool, 'manual')
    const id = await subscription(tenant)
    await pool.query("UPDATE billing_source_subscriptions SET hold='other_source',held_since=now() WHERE subscription_id=$1", [id])
    expect(await stateAs(id)).toMatchObject({ source: 'manual', hold: { reason: 'other_source' }, applied: null, usage: null, releases: [], first_applied_at: null })
  })

  it('has a null first_applied_at while no release was applied', async () => {
    const tenant = await seedTenant(pool)
    const id = await subscription(tenant)
    await insertRelease(pool, release(tenant, 'billing_source'))
    await revokeUnapplied(pool, tenant, 'billing_source')
    expect(await stateAs(id)).toMatchObject({ applied: null, first_applied_at: null, releases: [{ applied_at: null }] })
  })

  it('answers 404 not_found with a refused audit row for an unknown subscription, and 422 for an input with a key', async () => {
    const actor = await grantedActor(pool)
    const unknown = randomInt(1, 2 ** 47)
    expect(await askAs(pool, actor, stateOf(unknown))).toEqual({ status: 404, data: { code: 'not_found', message: 'not_found' } })
    expect((await auditRows(pool, actor)).map(row => [row.target, row.result, row.status, row.code])).toEqual([[String(unknown), 'authorized', null, null], [String(unknown), 'refused', 404, 'not_found']])
    await expectInvalidInput(pool, actor, stateOf(await subscription()), { extra: 1 })
  })
})
