import { randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { isTenantRetiring } from '../commercial/tenant-deletion-read.js'
import { transaction } from '../db.js'
import { onSharedRuntime } from '../entitlements/source.js'

export type OperationsSwitchRequest = { tenant_id: string; enabled: boolean; reason: string; actor: string }

/**
 * Sets the switch that lets the control plane run work for one tenant (`tenants.operations_enabled`), with its audit row in one
 * transaction. The row is locked, so of two calls only one reports a change and a hand-over (`tenant-hosting`) that landed first is seen;
 * a repeat writes nothing. A tenant hosted elsewhere is refused, and one that is being or has been deleted never gets its operations back
 * through here.
 */
export async function setOperationsSwitch(pool: Pool, { tenant_id, enabled, reason, actor }: OperationsSwitchRequest): Promise<{ changed: boolean }> {
  return transaction(pool, async client => {
    const tenant = (await client.query('SELECT hosting_model,status,operations_enabled FROM tenants WHERE id=$1 FOR UPDATE', [tenant_id])).rows[0]
    if (!tenant) throw new CommercialHttpError('not_found', 404)
    if (!onSharedRuntime(tenant.hosting_model)) throw new CommercialHttpError('tenant_hosted_elsewhere', 409)
    // The request can be `deleting` before the tenant's status says so.
    if (tenant.status === 'deleting' || tenant.status === 'deleted' || await isTenantRetiring(client, tenant_id)) throw new CommercialHttpError('tenant_retiring', 409)
    if (tenant.operations_enabled === enabled) return { changed: false }
    await client.query('UPDATE tenants SET operations_enabled=$2 WHERE id=$1', [tenant_id, enabled])
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)',
      [randomUUID(), actor, enabled ? 'tenant.operations.enabled' : 'tenant.operations.disabled', tenant_id, reason])
    return { changed: true }
  })
}
