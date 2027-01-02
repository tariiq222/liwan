import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { randomInt, randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { PLATFORM_SUBSCRIPTION_MAX_RELEASES, platformSubscriptionStateSchema } from '@liwan/commercial-contracts/platform/read'
import { migrate } from '../../../db.js'
import { url } from '../../../__tests__/commercial-helpers.js'
import { seedSubscription } from '../../../billing-source/__tests__/source-support.js'
import { MAPPING, seedTenant } from '../../../billing-source/__tests__/support.js'
import { recordUsage } from '../../../commercial/usage.js'
import { insertRelease, markApplied, revokeUnapplied } from '../../../entitlements/store.js'
import { createSubscriptionRoutes } from '../subscriptions.js'
import { runReadOnly } from './read-only-pool.js'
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
    expect(data.releases.map(item => [item.release_id, item.applied_at !== null])).toEqual([[pending.id, false], [second.id, true], [first.id, true]])
    expect(data).toMatchObject({ releases_total: 3, first_applied_at: data.releases[2]!.applied_at })
    expectNoMarker(answer, [secret])
    expect((await auditRows(pool, actor)).map(row => [row.route, row.target, row.result, row.status])).toEqual([
      ['subscriptions.state', String(id), 'authorized', null], ['subscriptions.state', String(id), 'succeeded', 200],
    ])
  })

  it('reads a delivered subscription through statements that are all plain reads', async () => {
    const tenant = await seedTenant(pool)
    const id = await subscription(tenant)
    const delivered = release(tenant, 'billing_source')
    await insertRelease(pool, delivered)
    await markApplied(pool, delivered.id)
    await recordUsage(pool, { tenant_id: tenant, observed_at: new Date(), metrics: { 'users.limit': 1 }, source: 'test' })
    await pool.query("UPDATE billing_source_subscriptions SET hold='delivery_failed',held_since=now() WHERE subscription_id=$1", [id])
    const [route] = createSubscriptionRoutes(() => ({ billingSourceMappingPath: mapping.path }))
    const { answer, sql } = await runReadOnly(route!, pool, stateOf(id))
    expect(platformSubscriptionStateSchema.parse(answer.data)).toMatchObject({ workspace: { id: tenant }, applied: { release_id: delivered.id }, releases_total: 1 })
    for (const table of ['billing_source_subscriptions', 'tenants t', 'shared_registry_bindings', 'entitlement_state', 'entitlement_releases', 'shared_jobs', 'usage_snapshots', 'catalog_releases'])
      expect(sql.some(statement => statement.includes(`FROM ${table}`)), table).toBe(true)
  })

  it('lists the newest releases only, and counts and dates them all', async () => {
    const tenant = await seedTenant(pool)
    const id = await subscription(tenant)
    const oldest = release(tenant, 'billing_source')
    await insertRelease(pool, oldest)
    await markApplied(pool, oldest.id)
    for (let index = 0; index < PLATFORM_SUBSCRIPTION_MAX_RELEASES; index += 1) await insertRelease(pool, release(tenant, 'billing_source'))
    await revokeUnapplied(pool, tenant, 'billing_source')
    const data = await stateAs(id)
    const applied = (await pool.query('SELECT applied_at FROM entitlement_releases WHERE id=$1', [oldest.id])).rows[0].applied_at as Date
    expect(data.releases).toHaveLength(PLATFORM_SUBSCRIPTION_MAX_RELEASES)
    expect(data.releases.map(item => item.release_id)).not.toContain(oldest.id)
    expect(data).toMatchObject({ releases_total: PLATFORM_SUBSCRIPTION_MAX_RELEASES + 1, first_applied_at: applied.toISOString() })
  })

  it('says which source feeds a workspace the billing source does not, and why the subscription is held', async () => {
    const tenant = await seedTenant(pool, 'manual')
    const id = await subscription(tenant)
    await pool.query("UPDATE billing_source_subscriptions SET hold='other_source',held_since=now() WHERE subscription_id=$1", [id])
    expect(await stateAs(id)).toMatchObject({ source: 'manual', hold: { reason: 'other_source' }, applied: null, usage: null, releases: [], first_applied_at: null })
  })

  it('says what the workspace refused the last delivery for only when the team can settle it, and only while the delivery is what holds', async () => {
    const tenant = await seedTenant(pool)
    const id = await subscription(tenant)
    const failed = (code: string) => pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,journal)
      VALUES($1::uuid,$2,$1::text,jsonb_build_object('operation','reconfigure','requestId',$1::text,'authority','{}'::jsonb),repeat('a',64),'test',1,'platform read test','failed',jsonb_build_object('error_code',$3::text))`, [randomUUID(), tenant, code])
    const hold = async (reason: string) => {
      await pool.query('UPDATE billing_source_subscriptions SET hold=$2,held_since=now() WHERE subscription_id=$1', [id, reason])
      return (await stateAs(id)).hold
    }
    expect(await hold('delivery_failed')).toMatchObject({ reason: 'delivery_failed', refusal: null })
    await failed('downgrade_below_usage')
    expect(await hold('delivery_failed')).toMatchObject({ reason: 'delivery_failed', refusal: 'downgrade_below_usage' })
    expect(await hold('delivery_in_flight')).toMatchObject({ reason: 'delivery_in_flight', refusal: null })
    await failed('runtime_timeout')
    expect(await hold('delivery_failed')).toMatchObject({ refusal: null })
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
