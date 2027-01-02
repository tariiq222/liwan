import { listPlatformActors, revokePlatformActor } from '../platform/actors.js'
import { parseActorArgs } from './platform-actor-args.js'
import type { CliCommand } from './args.js'

/** `actor-revoke <liwan-user-id> --issuer <trusted-issuer> --subject <uuid> --capability <capability> --operator <name> --reason ...`: ends a Liwan user's grant of a capability; the row stays as history. */
export const actorRevoke: CliCommand = async ({ pool, config, out }, args) => {
  const { issuer, subject, userId, capability, reason, operator, dryRun } = parseActorArgs(args, config.platform?.issuer)
  const what = `${capability} for ${issuer}/${subject} (Liwan user ${userId})`
  const grants = (await listPlatformActors(pool, { user_id: userId })).filter(grant => grant.issuer === issuer && grant.subject === subject && grant.capability === capability)
  if (grants.length === 0) throw new Error(`no grant of ${capability} for user ${userId}`)
  if (!grants.some(grant => grant.revoked_at === null)) { out(`already revoked: ${what}`); return }
  if (dryRun) { out(`dry run: would revoke ${what}`); return }
  const revoked = await revokePlatformActor(pool, { issuer, subject, user_id: userId, capability, by: operator, reason })
  out(revoked ? `revoked ${what}` : `already revoked: ${what}`)
}
