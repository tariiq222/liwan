import type { PoolClient } from 'pg'
import { transaction } from '../db.js'
import { tenantRetiringSql } from '../commercial/tenant-deletion-read.js'
import { setVendorSuspension } from '../entitlements/operator-status.js'
import type { TenantSource } from '../entitlements/source.js'
import type { ParsedArgs, CliContext } from './args.js'
import { recordCliAudit } from './audit.js'

type EntitlementStatus = { source: TenantSource; status: 'active' | 'suspended' | 'ended'; suspension_reason: 'non_payment' | 'vendor' | null }

/** The status row of a tenant a source other than billing feeds, locked. Refuses a tenant without one and a workspace being deleted. */
async function lockedStatus(client: PoolClient, tenantId: string): Promise<EntitlementStatus> {
  const status = (await client.query('SELECT source,status,suspension_reason FROM entitlement_state WHERE control_tenant_id=$1 FOR UPDATE', [tenantId])).rows[0] as EntitlementStatus | undefined
  if (!status) throw new Error('no entitlement state')
  const retiring = (await client.query(`SELECT ${tenantRetiringSql('c.id')} AS retiring FROM customers c WHERE c.tenant_id=$1`, [tenantId])).rows[0]
  if (retiring?.retiring === true) throw new Error('tenant_retiring')
  return status
}

/**
 * `suspend` for a tenant whose source is not billing: no billing subscription exists to suspend, so the vendor suspension is
 * written to the tenant's entitlement status (the full lockout, which a source's own status never lifts) with its audit row.
 */
export async function suspendEntitlement({ pool, out }: CliContext, tenantId: string, parsed: ParsedArgs): Promise<void> {
  const where = `tenant ${tenantId}`
  const outcome = await transaction(pool, async client => {
    const status = await lockedStatus(client, tenantId)
    if (status.status === 'ended') throw new Error('tenant is ended; it cannot be suspended')
    if (status.status === 'suspended' && status.suspension_reason === 'vendor') return `already suspended: ${where}`
    if (status.status === 'suspended') throw new Error(`tenant is suspended for ${status.suspension_reason}; a vendor suspension applies to an active tenant`)
    if (parsed.dryRun) return `dry run: would suspend ${where} (source ${status.source}, now active)`
    if (!await setVendorSuspension(client, tenantId, true)) throw new Error('tenant status changed meanwhile; run the command again')
    await recordCliAudit(client, parsed, { action: 'tenant.vendor_suspended', subject: tenantId, metadata: { source: status.source } })
    return `suspended ${where}`
  })
  out(outcome)
}

/** `resume` for a tenant whose source is not billing: lifts the vendor suspension only; a non-payment suspension is the source's to lift. */
export async function resumeEntitlement({ pool, out }: CliContext, tenantId: string, parsed: ParsedArgs): Promise<void> {
  const where = `tenant ${tenantId}`
  const outcome = await transaction(pool, async client => {
    const status = await lockedStatus(client, tenantId)
    if (status.status === 'ended') throw new Error('tenant is ended; it cannot be resumed')
    if (status.status === 'active') return `not suspended: ${where} (now active)`
    if (status.suspension_reason !== 'vendor') return `not suspended by the vendor: ${where} (now suspended for ${status.suspension_reason})`
    if (parsed.dryRun) return `dry run: would resume ${where} (source ${status.source})`
    if (!await setVendorSuspension(client, tenantId, false)) throw new Error('tenant status changed meanwhile; run the command again')
    await recordCliAudit(client, parsed, { action: 'tenant.vendor_resumed', subject: tenantId, metadata: { source: status.source } })
    return `resumed ${where}`
  })
  out(outcome)
}
