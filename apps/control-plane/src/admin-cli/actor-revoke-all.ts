import { listPlatformActors, revokeAllPlatformActors } from '../platform/actors.js'
import { parseArgs, type CliCommand } from './args.js'

/** Instance replacement: all grants, across issuers and accounts, only on an explicitly confirmed operator command. */
export const actorRevokeAll: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: [], options: ['confirm'] })
  if (parsed.options.confirm !== 'revoke-all-platform-grants') throw new Error('--confirm revoke-all-platform-grants required; pause platform admissions and workers before replacing the instance')
  if (parsed.dryRun) {
    const count = (await listPlatformActors(pool)).filter(grant => grant.revoked_at === null).length
    out(`dry run: would revoke ${count} platform grant(s)`)
    return
  }
  const count = await revokeAllPlatformActors(pool, { by: parsed.operator, reason: parsed.reason })
  out(`revoked ${count} platform grant(s); rematch verified identities before granting again`)
}
