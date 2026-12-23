import { SUSPENDABLE, suspendSubscription } from '../commercial/suspension.js'
import { assertSubscriptionNotRetiring } from '../commercial/tenant-deletion-read.js'
import { parseArgs, uuid, type CliCommand } from './args.js'
import { tenantSource, tenantSubscription } from './tenant-subscription.js'
import { suspendEntitlement } from './vendor-suspension.js'

/** `suspend <tenant-id> --reason ...`: the vendor's suspension, from the host (a payment does not lift it; `resume` does). A billing tenant's subscription is suspended; a tenant another source feeds is suspended in its entitlement status. */
export const suspend: CliCommand = async (context, args) => {
  const { pool, out } = context
  const parsed = parseArgs(args, { positional: ['tenant-id'] })
  const tenantId = uuid(parsed.positional[0])
  if (await tenantSource(pool, tenantId) !== 'billing') return suspendEntitlement(context, tenantId, parsed)
  const subscription = await tenantSubscription(pool, tenantId)
  const where = `tenant ${tenantId} subscription ${subscription.id}`
  if (subscription.state === 'suspended' && subscription.manual_suspension) { out(`already suspended: ${where}`); return }
  if (!SUSPENDABLE.includes(subscription.state)) throw new Error(`subscription is ${subscription.state}; it cannot be suspended`)
  await assertSubscriptionNotRetiring(pool, subscription.id)
  if (parsed.dryRun) { out(`dry run: would suspend ${where} (now ${subscription.state})`); return }
  await suspendSubscription(pool, { subscription_id: subscription.id, reason: parsed.reason, actor: parsed.operator })
  out(`suspended ${where}`)
}
