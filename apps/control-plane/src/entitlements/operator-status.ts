import type { PoolClient } from 'pg'
import { declareWriter } from './source.js'

/**
 * The vendor's suspension of a tenant (host CLI and platform API), whatever source feeds it: active to suspended with reason `vendor`, or back.
 * The writer is `operator`, which the database guard limits to exactly these two moves on a tenant that is not ended. Returns false
 * when nothing changed (the tenant was not in the state the move starts from). The status trigger queues the push to Odoo.
 */
export async function setVendorSuspension(client: Pick<PoolClient, 'query'>, tenantId: string, suspended: boolean): Promise<boolean> {
  await declareWriter(client, 'operator')
  const written = suspended
    ? await client.query("UPDATE entitlement_state SET status='suspended',suspension_reason='vendor' WHERE control_tenant_id=$1 AND status='active'", [tenantId])
    : await client.query("UPDATE entitlement_state SET status='active',suspension_reason=NULL WHERE control_tenant_id=$1 AND status='suspended' AND suspension_reason='vendor'", [tenantId])
  return written.rowCount === 1
}
