import { moveVendorSuspension } from '../entitlements/vendor-suspension.js'
import { parseArgs, uuid, type CliCommand } from './args.js'

/** `resume <tenant-id> --reason ...`: lets a suspended tenant work again, by the vendor route's own rule (a tenant another source feeds: its vendor suspension in the entitlement status). */
export const resume: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: ['tenant-id'] })
  const tenantId = uuid(parsed.positional[0])
  const { result, source, subscription_id, state, suspension_reason } = await moveVendorSuspension(pool, { tenant_id: tenantId, move: 'resume', reason: parsed.reason, actor: parsed.operator, dry_run: parsed.dryRun })
  const where = `tenant ${tenantId}${subscription_id ? ` subscription ${subscription_id}` : ''}`
  if (result === 'unchanged') {
    out(state === 'suspended' ? `not suspended by the vendor: ${where} (now suspended for ${suspension_reason})` : `not suspended: ${where} (now ${state})`)
    return
  }
  if (result === 'would_change') { out(`dry run: would resume ${where}${subscription_id ? '' : ` (source ${source})`}`); return }
  out(`resumed ${where}`)
}
