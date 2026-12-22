import type { Pool } from 'pg'

export type TenantSubscription = { id: string; state: string; manual_suspension: boolean }

/** The control tenant's subscription, the one the vendor routes act on. A missing tenant or a tenant without a subscription is an explicit refusal. */
export async function tenantSubscription(pool: Pool, tenantId: string): Promise<TenantSubscription> {
  if (!(await pool.query('SELECT 1 FROM tenants WHERE id=$1', [tenantId])).rowCount) throw new Error('tenant not found')
  const row = (await pool.query('SELECT id,state,manual_suspension FROM subscriptions WHERE tenant_id=$1 ORDER BY created_at DESC, id DESC LIMIT 1', [tenantId])).rows[0]
  if (!row) throw new Error('tenant has no subscription; suspension is not available for it')
  return row as TenantSubscription
}
