import { actorHasCapability, assertPlatformAccountMetadata, grantPlatformActor } from '../platform/actors.js'
import { parseActorArgs } from './platform-actor-args.js'
import type { CliCommand } from './args.js'

/** `actor-grant <liwan-user-id> --issuer <trusted-issuer> --subject <uuid> --capability <capability> --operator <name> --reason ...`: gives a Liwan user a capability on the platform API. */
export const actorGrant: CliCommand = async ({ pool, config, out }, args) => {
  const { issuer, subject, userId, capability, reason, operator, dryRun } = parseActorArgs(args, config.platform?.issuer)
  const identity = { issuer, subject, user_id: userId }
  await assertPlatformAccountMetadata(pool, identity)
  const what = `${capability} for ${issuer}/${subject} (Liwan user ${userId})`
  if (await actorHasCapability(pool, identity, capability)) { out(`already granted: ${what}`); return }
  if (dryRun) { out(`dry run: would grant ${what}`); return }
  // A grant that landed between the read above and the call is another writer's: the active grant returned names who made it.
  const grant = await grantPlatformActor(pool, { ...identity, capability, by: operator, reason })
  out(grant.granted_by === operator ? `granted ${what}` : `already granted: ${what}`)
}
