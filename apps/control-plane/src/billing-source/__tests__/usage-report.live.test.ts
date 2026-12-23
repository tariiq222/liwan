import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { url } from '../../__tests__/commercial-helpers.js'
import { migrate } from '../../db.js'
import { reportUsages, usageLinesOf } from '../usage-report.js'
import { seedSubscription } from './source-support.js'
import { MAPPING, seedTenant } from './support.js'

const suite = url ? describe : describe.skip
const LINES = [
  { product_code: 'APP-CRM', quantity: 1, free_until: null },
  { product_code: 'USERS-EXTRA', quantity: 2, free_until: null },
  { product_code: 'STORAGE-10GB', quantity: 1, free_until: null },
  { product_code: 'SETUP-FEE', quantity: 1, free_until: null },
  { product_code: 'NOT-IN-THE-MAPPING', quantity: 1, free_until: null },
]

suite('billing source usage report', () => {
  const pool = new Pool({ connectionString: url })
  const snapshot = (tenantId: string, metrics: Record<string, number>, freshness = 'fresh') =>
    pool.query('INSERT INTO usage_snapshots(tenant_id,freshness,metrics,source) VALUES($1,$2,$3::jsonb,$4)', [tenantId, freshness, JSON.stringify(metrics), 'test'])
  /** The tenant's applied release, which says what it may use. */
  async function release(tenantId: string, features: Record<string, number | null>): Promise<void> {
    const id = randomUUID()
    await pool.query("INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized,applied_at) VALUES($1,$2,'billing_source',$3,$4::jsonb,true,now())",
      [id, tenantId, randomUUID(), JSON.stringify({ modules: [], features, digest: 'd', compiler_version: 1 })])
    await pool.query('UPDATE entitlement_state SET applied_release_id=$2 WHERE control_tenant_id=$1', [tenantId, id])
  }

  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await pool.query('TRUNCATE billing_source_writebacks, billing_source_activations, billing_source_subscriptions CASCADE') })
  afterAll(async () => { await pool.end() })

  it('reports what the tenant uses and may use for the lines the mapping reads as users or storage, and for no other line', async () => {
    const tenant = await seedTenant(pool)
    await seedSubscription(pool, { id: 41, tenantId: tenant, lines: LINES })
    await release(tenant, { 'users.limit': 5, 'storage.limit_mb': 20480 })
    await snapshot(tenant, { 'users.limit': 3, 'storage.limit_mb': 1000 })
    await snapshot(tenant, { 'users.limit': 4, 'storage.limit_mb': 5000 })
    expect(await usageLinesOf(pool, '41', MAPPING)).toEqual([
      { product_code: 'USERS-EXTRA', used: 4, limit: 5 },
      { product_code: 'STORAGE-10GB', used: 5000, limit: 20480 },
    ])
  })

  it('leaves the limit out when the release has none (unlimited) and the line out when its metric is missing', async () => {
    const tenant = await seedTenant(pool)
    await seedSubscription(pool, { id: 41, tenantId: tenant, lines: LINES })
    await release(tenant, { 'users.limit': null })
    await snapshot(tenant, { 'users.limit': 4 })
    expect(await usageLinesOf(pool, '41', MAPPING)).toEqual([{ product_code: 'USERS-EXTRA', used: 4 }])
  })

  it('reports nothing before a fresh snapshot exists, for an unbound subscription, or for a tenant another source feeds', async () => {
    const tenant = await seedTenant(pool)
    await seedSubscription(pool, { id: 41, tenantId: tenant, lines: LINES })
    expect(await usageLinesOf(pool, '41', MAPPING)).toEqual([])
    await snapshot(tenant, { 'users.limit': 4 }, 'stale')
    expect(await usageLinesOf(pool, '41', MAPPING)).toEqual([])
    await seedSubscription(pool, { id: 42, lines: LINES })
    expect(await usageLinesOf(pool, '42', MAPPING)).toEqual([])
    const manual = await seedTenant(pool, 'manual')
    await seedSubscription(pool, { id: 43, tenantId: manual, lines: LINES })
    await snapshot(manual, { 'users.limit': 4 })
    expect(await usageLinesOf(pool, '43', MAPPING)).toEqual([])
  })

  it('queues the usage of each subscription this source feeds that has something to report, and skips an ended one', async () => {
    const fed = await seedTenant(pool)
    const ended = await seedTenant(pool)
    const silent = await seedTenant(pool)
    await seedSubscription(pool, { id: 41, tenantId: fed, lines: LINES })
    await seedSubscription(pool, { id: 42, tenantId: ended, lines: LINES, status: 'ended' })
    await seedSubscription(pool, { id: 43, tenantId: silent, lines: LINES })
    for (const tenant of [fed, ended]) await snapshot(tenant, { 'users.limit': 1 })
    expect(await reportUsages(pool, MAPPING)).toBe(2)
    const rows = (await pool.query("SELECT subscription_id::text AS id, body FROM billing_source_writebacks WHERE kind='usage' ORDER BY subscription_id")).rows
    expect(rows).toEqual([{ id: '41', body: { lines: [{ product_code: 'USERS-EXTRA', used: 1 }] } }])
  })
})
