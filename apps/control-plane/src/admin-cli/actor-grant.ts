import { actorHasCapability, grantPlatformActor } from '../platform/actors.js'
import { parseActorArgs } from './platform-actor-args.js'
import type { CliCommand } from './args.js'

/** `actor-grant <liwan-user-id> --capability <capability> --reason ...`: gives a Liwan user a capability on the platform API. */
export const actorGrant: CliCommand = async ({ pool, out }, args) => {
  const { userId, capability, reason, operator, dryRun } = parseActorArgs(args)
  const what = `${capability} for Liwan user ${userId}`
  if (await actorHasCapability(pool, userId, capability)) { out(`already granted: ${what}`); return }
  if (dryRun) { out(`dry run: would grant ${what}`); return }
  // A grant that landed between the read above and the call is another writer's: the active grant returned names who made it.
  const grant = await grantPlatformActor(pool, { user_id: userId, capability, by: operator, reason })
  out(grant.granted_by === operator ? `granted ${what}` : `already granted: ${what}`)
}
