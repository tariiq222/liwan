import { actorHasCapability, grantPlatformActor } from '../platform/actors.js'
import { parseActorArgs } from './platform-actor-args.js'
import type { CliCommand } from './args.js'

/** `actor-grant <liwan-user-id> --capability <capability> --reason ...`: gives a Liwan user a capability on the platform API. */
export const actorGrant: CliCommand = async ({ pool, out }, args) => {
  const { userId, capability, reason, operator, dryRun } = parseActorArgs(args)
  const what = `${capability} for Liwan user ${userId}`
  if (await actorHasCapability(pool, userId, capability)) { out(`already granted: ${what}`); return }
  if (dryRun) { out(`dry run: would grant ${what}`); return }
  await grantPlatformActor(pool, { user_id: userId, capability, by: operator, reason })
  out(`granted ${what}`)
}
