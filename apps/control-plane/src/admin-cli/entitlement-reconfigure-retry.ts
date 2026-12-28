import { retryManualReconfigure } from '../shared/manual-reconfigure-retry.js'
import { parseArgs, uuid, type CliCommand } from './args.js'

/** Explicitly confirms the tenant, immutable job digest and quarantine attempt. The ordinary worker executes the job. */
export const entitlementReconfigureRetry: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: ['tenant-id', 'job-id'], options: ['confirm'] })
  const tenantId = uuid(parsed.positional[0]), jobId = uuid(parsed.positional[1])
  const parts = parsed.options.confirm?.split('/')
  if (!parts || parts.length !== 5 || parts[0] !== tenantId || parts[1] !== jobId || !/^[1-9][0-9]*$/.test(parts[3]!) || !/^[a-f0-9]{64}$/.test(parts[4]!))
    throw Error('--confirm <tenant-id>/<job-id>/<attempt-id>/<fence>/<payload-digest> required for this exact target')
  const result = await retryManualReconfigure(pool, { tenantId, jobId, attemptId: uuid(parts[2]), fence: Number(parts[3]), payloadDigest: parts[4]!, ...parsed })
  const prefix = result === 'queued' ? 'retry queued:' : result === 'already_queued' ? 'already queued:' : 'dry run: would retry'
  out(`${prefix} manual entitlement job ${jobId} for tenant ${tenantId}`)
}
