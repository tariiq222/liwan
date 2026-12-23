import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool, type PoolClient } from 'pg'
import { migrate, transaction } from '../db.js'
import { setVendorSuspension } from '../entitlements/operator-status.js'
import { declareWriter, type TenantSource } from '../entitlements/source.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
const SOURCES: TenantSource[] = ['billing', 'billing_source', 'manual']
const REFUSED = /entitlement_source_refused|entitlement_source_switch_refused|entitlement_ended/

const suite = url ? describe : describe.skip
suite('the operator writer of the entitlement state guard (requires CONTROL_TEST_DATABASE_URL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  /** A tenant of the given source whose state row its own source wrote. */
  async function tenant(source: TenantSource, state: { status: 'active' | 'suspended' | 'ended'; reason?: 'non_payment' | 'vendor' } = { status: 'active' }): Promise<string> {
    const id = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Operator writer','saas','shared_managed',$2,true)", [id, `op-${id}`])
    await transaction(pool, async client => {
      await declareWriter(client, source)
      await client.query('INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,$2)', [id, source])
      if (state.status !== 'active') {
        await client.query('UPDATE entitlement_state SET status=$2,suspension_reason=$3,ended_at=CASE WHEN $2=\'ended\' THEN now() END WHERE control_tenant_id=$1', [id, state.status, state.reason ?? null])
      }
    })
    return id
  }
  const asOperator = (action: (client: PoolClient) => Promise<unknown>) => transaction(pool, async client => { await declareWriter(client, 'operator'); return action(client) })
  const status = async (id: string) => (await pool.query('SELECT status,suspension_reason,source FROM entitlement_state WHERE control_tenant_id=$1', [id])).rows[0]

  it.each(SOURCES)('lets the operator suspend and resume a %s tenant under the vendor reason, and queues the push', async source => {
    const id = await tenant(source)
    expect(await asOperator(client => setVendorSuspension(client, id, true))).toBe(true)
    expect(await status(id)).toEqual({ status: 'suspended', suspension_reason: 'vendor', source })
    expect(await asOperator(client => setVendorSuspension(client, id, true))).toBe(false)
    const pending = (await pool.query('SELECT status_pending_since FROM entitlement_state WHERE control_tenant_id=$1', [id])).rows[0]
    expect(pending.status_pending_since).not.toBeNull()
    expect(await asOperator(client => setVendorSuspension(client, id, false))).toBe(true)
    expect(await status(id)).toEqual({ status: 'active', suspension_reason: null, source })
    expect(await asOperator(client => setVendorSuspension(client, id, false))).toBe(false)
  })

  it('refuses the operator on an ended tenant', async () => {
    const id = await tenant('manual', { status: 'ended' })
    await expect(asOperator(client => client.query("UPDATE entitlement_state SET status='suspended',suspension_reason='vendor' WHERE control_tenant_id=$1", [id]))).rejects.toThrow(REFUSED)
    await expect(asOperator(client => client.query("UPDATE entitlement_state SET status='active',suspension_reason=NULL WHERE control_tenant_id=$1", [id]))).rejects.toThrow(REFUSED)
    expect(await asOperator(client => setVendorSuspension(client, id, true))).toBe(false)
    expect((await status(id)).status).toBe('ended')
  })

  it('refuses the operator any status write other than entering or leaving the vendor suspension', async () => {
    const paying = await tenant('billing_source', { status: 'suspended', reason: 'non_payment' })
    const vendor = await tenant('billing_source', { status: 'suspended', reason: 'vendor' })
    const active = await tenant('billing_source')
    const attempts: [string, string, string, unknown[]][] = [
      ['lifting a non-payment suspension', paying, "UPDATE entitlement_state SET status='active',suspension_reason=NULL WHERE control_tenant_id=$1", []],
      ['turning a non-payment suspension into a vendor one', paying, "UPDATE entitlement_state SET suspension_reason='vendor' WHERE control_tenant_id=$1", []],
      ['suspending for non-payment', active, "UPDATE entitlement_state SET status='suspended',suspension_reason='non_payment' WHERE control_tenant_id=$1", []],
      ['ending a tenant', active, "UPDATE entitlement_state SET status='ended',ended_at=now() WHERE control_tenant_id=$1", []],
      ['ending a vendor-suspended tenant', vendor, "UPDATE entitlement_state SET status='ended',suspension_reason=NULL,ended_at=now() WHERE control_tenant_id=$1", []],
    ]
    for (const [what, id, sql, params] of attempts) {
      await expect(asOperator(client => client.query(sql, [id, ...params])), what).rejects.toThrow(REFUSED)
    }
    expect(await status(paying)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment' })
    expect(await status(vendor)).toMatchObject({ status: 'suspended', suspension_reason: 'vendor' })
    expect(await status(active)).toMatchObject({ status: 'active', suspension_reason: null })
  })

  it('refuses the operator a state row, a release and a change of source', async () => {
    const id = await tenant('manual')
    const fresh = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Operator writer','saas','shared_managed',$2,true)", [fresh, `op-${fresh}`])
    await expect(asOperator(client => client.query("INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,'manual')", [fresh]))).rejects.toThrow(REFUSED)
    await expect(asOperator(client => client.query("UPDATE entitlement_state SET source='billing_source' WHERE control_tenant_id=$1", [id]))).rejects.toThrow(REFUSED)
    const release = (client: PoolClient) => client.query(`INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized)
      VALUES($1,$2,'manual',$3,'{"modules":[],"features":{},"digest":"d","compiler_version":1}',true)`, [randomUUID(), id, randomUUID()])
    await expect(asOperator(release)).rejects.toThrow('entitlement_source_refused')
    // The tenant's own source still inserts it: the refusal is the operator's.
    await transaction(pool, async client => { await declareWriter(client, 'manual'); await release(client) })
    expect((await pool.query('SELECT count(*)::int AS n FROM entitlement_releases WHERE control_tenant_id=$1', [id])).rows[0].n).toBe(1)
    expect((await status(id)).source).toBe('manual')
  })

  it('refuses a status write when no writer is declared, the vendor moves included', async () => {
    const active = await tenant('manual')
    const vendor = await tenant('manual', { status: 'suspended', reason: 'vendor' })
    const undeclared = (sql: string, id: string) => transaction(pool, client => client.query(sql, [id]))
    await expect(undeclared("UPDATE entitlement_state SET status='suspended',suspension_reason='vendor' WHERE control_tenant_id=$1", active)).rejects.toThrow('entitlement_source_refused')
    await expect(undeclared("UPDATE entitlement_state SET status='active',suspension_reason=NULL WHERE control_tenant_id=$1", vendor)).rejects.toThrow('entitlement_source_refused')
    expect(await status(active)).toMatchObject({ status: 'active', suspension_reason: null })
    expect(await status(vendor)).toMatchObject({ status: 'suspended', suspension_reason: 'vendor' })
  })

  it('keeps the source writers as they were: only the tenant\'s own source writes its status', async () => {
    const id = await tenant('billing_source')
    for (const writer of ['billing', 'manual'] as const) {
      await expect(transaction(pool, async client => {
        await declareWriter(client, writer)
        await client.query("UPDATE entitlement_state SET status='suspended',suspension_reason='non_payment' WHERE control_tenant_id=$1", [id])
      })).rejects.toThrow('entitlement_source_refused')
    }
    await transaction(pool, async client => {
      await declareWriter(client, 'billing_source')
      await client.query("UPDATE entitlement_state SET status='suspended',suspension_reason='non_payment' WHERE control_tenant_id=$1", [id])
    })
    expect(await status(id)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment' })
  })
})
