import type { Pool } from 'pg'
import { sourceOf, type TenantSource } from '../entitlements/source.js'

export type TenantSubscription = { id: string; state: string; manual_suspension: boolean }

/** The source that feeds the control tenant (a tenant without an entitlement state row is billing's). A missing tenant is an explicit refusal. */
export async function tenantSource(pool: Pool, tenantId: string): Promise<TenantSource> {
  if (!(await pool.query('SELECT 1 FROM tenants WHERE id=$1', [tenantId])).rowCount) throw new Error('tenant not found')
  return (await sourceOf(pool, tenantId)) ?? 'billing'
}

/** The billing tenant's subscription, the one the vendor routes act on. A tenant without a subscription is an explicit refusal. */
export async function tenantSubscription(pool: Pool, tenantId: string): Promise<TenantSubscription> {
  const row = (await pool.query('SELECT id,state,manual_suspension FROM subscriptions WHERE tenant_id=$1 ORDER BY created_at DESC, id DESC LIMIT 1', [tenantId])).rows[0]
  if (!row) throw new Error('tenant has no subscription; suspension is not available for it')
  return row as TenantSubscription
}
