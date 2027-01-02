import { PLATFORM_CAPABILITIES, platformActorIdSchema, platformActorSubjectSchema, platformIssuerSchema, platformCapabilitySchema, type PlatformCapability } from '@liwan/commercial-contracts/platform'
import { parseArgs } from './args.js'

/** What `actor-grant` and `actor-revoke` share: one Liwan user id, one capability, and the break-glass flags. */
export function parseActorArgs(args: string[], trustedIssuer: string | undefined) {
  const parsed = parseArgs(args, { positional: ['liwan-user-id'], options: ['capability', 'issuer', 'subject'] })
  if (!trustedIssuer) throw new Error('platform issuer must be configured')
  const issuer = platformIssuerSchema.safeParse(parsed.options.issuer)
  if (!issuer.success || issuer.data !== trustedIssuer) throw new Error('--issuer must equal the configured trusted platform issuer')
  const subject = platformActorSubjectSchema.safeParse(parsed.options.subject)
  if (!subject.success) throw new Error('--subject requires a canonical permanent account UUID')
  const userText = parsed.positional[0]!
  const userId = platformActorIdSchema.safeParse(/^[1-9][0-9]{0,15}$/.test(userText) ? Number(userText) : NaN)
  if (!userId.success) throw new Error('Liwan user id (a positive integer) required')
  const capability = platformCapabilitySchema.safeParse(parsed.options.capability)
  if (!capability.success) throw new Error(`--capability required, one of: ${PLATFORM_CAPABILITIES.join(', ')}`)
  return { issuer: issuer.data, subject: subject.data, userId: userId.data, capability: capability.data as PlatformCapability, reason: parsed.reason, operator: parsed.operator, dryRun: parsed.dryRun }
}
