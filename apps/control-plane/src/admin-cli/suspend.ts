import { moveVendorSuspension } from '../entitlements/vendor-suspension.js'
import { parseArgs, uuid, type CliCommand } from './args.js'

/** `suspend <tenant-id> --reason ...`: the vendor's suspension, from the host (a payment does not lift it; `resume` does). A billing tenant's subscription is suspended; a tenant another source feeds is suspended in its entitlement status. */
export const suspend: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: ['tenant-id'] })
  const tenantId = uuid(parsed.positional[0])
  const { result, source, subscription_id, state } = await moveVendorSuspension(pool, { tenant_id: tenantId, move: 'suspend', reason: parsed.reason, actor: parsed.operator, dry_run: parsed.dryRun })
  const where = `tenant ${tenantId}${subscription_id ? ` subscription ${subscription_id}` : ''}`
  if (result === 'unchanged') { out(`already suspended: ${where}`); return }
  if (result === 'would_change') { out(`dry run: would suspend ${where} (${subscription_id ? '' : `source ${source}, `}now ${state})`); return }
  out(`suspended ${where}`)
}
